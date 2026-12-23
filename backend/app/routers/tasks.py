import json
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Literal, Optional
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException

from ..auth import CurrentUser
from ..clock import logical_date, logical_day_start, logical_today
from ..db import MAX_TASKS, app_timezone, db_dep, log_event, now_iso, require_room, write_lock
from ..schemas import ReorderRequest, Source, TaskCreate, TaskUpdate

router = APIRouter(prefix="/api/tasks", tags=["tasks"])

# Every query here is scoped to the signed-in user. A task that exists but
# belongs to someone else is reported exactly like one that doesn't exist
# (404), so ids can't be probed. Positions are per user: each user's lists
# are ordered among their own tasks only.


# backlog_origin: the task was created on the all-tasks list rather than on
# today. Derived from the created event so it never drifts, and unaffected by
# later moves between the lists. The recently completed section keys off it.
TASK_SELECT = """
    SELECT t.*,
           EXISTS (SELECT 1 FROM task_events e
                   WHERE e.task_id = t.id AND e.event_type = 'created'
                     AND json_extract(e.payload, '$.today') = 0) AS backlog_origin
    FROM tasks t
"""


def row_to_task(row: sqlite3.Row) -> dict:
    t = dict(row)
    for f in ("starred", "recurring", "today_flag", "backlog_origin"):
        t[f] = bool(t[f])
    return t


def fetch_task(conn: sqlite3.Connection, task_id: int, user_id: int) -> dict:
    """The caller's task, or 404. The one way handlers load a task by id."""
    row = conn.execute(f"{TASK_SELECT} WHERE t.id = ? AND t.user_id = ?", (task_id, user_id)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Task not found")
    return row_to_task(row)


def check_board(conn: sqlite3.Connection, board_id: Optional[int], user_id: int) -> None:
    """A board id on a task must be one of the caller's boards."""
    if board_id is None:
        return
    if conn.execute("SELECT 1 FROM boards WHERE id = ? AND user_id = ?", (board_id, user_id)).fetchone() is None:
        raise HTTPException(status_code=404, detail="Board not found")


def next_position(conn: sqlite3.Connection, user_id: int) -> int:
    return conn.execute(
        "SELECT COALESCE(MAX(position), 0) FROM tasks WHERE user_id = ?", (user_id,)
    ).fetchone()[0] + 1


@router.get("")
def list_tasks(
    user: CurrentUser,
    view: Literal["today", "backlog", "all"] = "all",
    board_id: Optional[int] = None,
    conn: sqlite3.Connection = Depends(db_dep),
):
    where, params = ["t.user_id = ?"], [user["id"]]
    if view == "today":
        where.append("today_flag = 1 AND state != 'dropped'")
    elif view == "backlog":
        where.append("state NOT IN ('done','dropped')")
    if board_id is not None:
        where.append("board_id = ?")
        params.append(board_id)
    sql = TASK_SELECT + " WHERE " + " AND ".join(where) + " ORDER BY t.position ASC, t.id ASC"
    return [row_to_task(r) for r in conn.execute(sql, params).fetchall()]


def today_insert_position(conn: sqlite3.Connection, user_id: int, deadline: Optional[str]) -> int:
    """Position for a task joining the today list (created there or promoted
    by hand): the top, except that
    open tasks due sooner keep their place above it. Deadlines are naive
    local strings, so lexical order is chronological; a task without one
    counts as due last. Frees the slot by shifting everything at or below
    it down one, so relative order elsewhere (the backlog) is untouched.
    Falls back past the current maximum when every open today task is due
    sooner or the list is empty."""
    rows = conn.execute(
        """SELECT position, deadline FROM tasks
           WHERE user_id = ? AND today_flag = 1 AND recurring = 0 AND state NOT IN ('done','dropped')
           ORDER BY position ASC, id ASC""",
        (user_id,),
    ).fetchall()
    for r in rows:
        sooner = r["deadline"] is not None and (deadline is None or r["deadline"] < deadline)
        if not sooner:
            conn.execute(
                "UPDATE tasks SET position = position + 1 WHERE user_id = ? AND position >= ?",
                (user_id, r["position"]),
            )
            return r["position"]
    return next_position(conn, user_id)


@router.post("", status_code=201)
def create_task(body: TaskCreate, user: CurrentUser, conn: sqlite3.Connection = Depends(db_dep)):
    uid = user["id"]
    write_lock(conn)
    require_room(conn, "SELECT COUNT(*) FROM tasks WHERE user_id = ?", (uid,), MAX_TASKS, "tasks")
    check_board(conn, body.board_id, uid)
    today_flag = 1 if (body.today or body.recurring) else 0
    deadline = body.deadline
    if body.today and not body.recurring and deadline is None:
        # A task added straight to the today list is due by the end of the
        # calendar day it was created on. Naive local time, matching what the
        # dashboard's datetime picker saves.
        tz = ZoneInfo(app_timezone(conn))
        deadline = datetime.now(tz).strftime("%Y-%m-%dT23:59")
    if body.today and not body.recurring:
        position = today_insert_position(conn, uid, deadline)
    else:
        position = next_position(conn, uid)
    # The column's CHECK predates "mcp", and SQLite can't widen a CHECK without
    # rebuilding the table. The created event below records the real source.
    stored_source = None if body.source == "mcp" else body.source
    cur = conn.execute(
        """INSERT INTO tasks (user_id, title, notes, handling, position, starred, recurring, board_id,
                              deadline, commitment_at, effort, state, today_flag, source, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            uid, body.title, body.notes, body.handling, position, int(body.starred),
            int(body.recurring), body.board_id, deadline, body.commitment_at,
            body.effort, body.state, today_flag, stored_source, now_iso(),
        ),
    )
    task_id = cur.lastrowid
    log_event(conn, task_id, "created", {"source": body.source, "today": bool(today_flag)})
    if today_flag:
        log_event(conn, task_id, "promoted", {"reason": "created_for_today", "source": body.source})
    conn.commit()
    return fetch_task(conn, task_id, uid)


@router.get("/{task_id}")
def get_task(task_id: int, user: CurrentUser, conn: sqlite3.Connection = Depends(db_dep)):
    return fetch_task(conn, task_id, user["id"])


@router.get("/{task_id}/events")
def task_events(task_id: int, user: CurrentUser, conn: sqlite3.Connection = Depends(db_dep)):
    fetch_task(conn, task_id, user["id"])
    rows = conn.execute(
        "SELECT * FROM task_events WHERE task_id = ? ORDER BY id DESC LIMIT 100", (task_id,)
    ).fetchall()
    out = []
    for r in rows:
        e = dict(r)
        e["payload"] = json.loads(e["payload"]) if e["payload"] else None
        out.append(e)
    return out


# How many week columns the per-task heatmap covers, the current week
# included: about six months. The drawer mirrors this as WEEKS in
# recurring-heatmap.tsx for its loading placeholder. Change both together.
HEATMAP_WEEKS = 26


def _heat_status(state: Optional[str]) -> str:
    """A task state as one of the heatmap's three looks. Blocked counts as
    started; dropped (or anything unknown) as not started."""
    if state == "done":
        return "done"
    if state in ("in_progress", "blocked"):
        return "in_progress"
    return "not_started"


@router.get("/{task_id}/heatmap")
def task_heatmap(task_id: int, user: CurrentUser, conn: sqlite3.Connection = Depends(db_dep)):
    """How one task ended each logical day of the last HEATMAP_WEEKS weeks,
    oldest first: 'done', 'in_progress', 'not_started', or 'absent' for days
    before the task existed. The drawer draws a recurring task's history
    from it as a grid with one column per week, so the list starts on a
    Sunday and ends today, partway through the last column.

    Tasks only store current state, so past days are replayed from the
    event log, as day history is. The rollover resets a recurring task every
    morning without logging a state change, so each day starts out not
    started and the last state event inside it decides how it ended. Days
    are logical days (clock.py): a task finished at 1am counts for the day
    before. Today is read from the task itself, which is the live state.
    """
    task = fetch_task(conn, task_id, user["id"])
    tz = ZoneInfo(app_timezone(conn))
    today = logical_today(tz)
    # date.weekday() counts from Monday; the grid's weeks start on Sunday.
    this_sunday = today - timedelta(days=(today.weekday() + 1) % 7)
    first = this_sunday - timedelta(weeks=HEATMAP_WEEKS - 1)

    rows = conn.execute(
        """SELECT event_type, payload, created_at FROM task_events
           WHERE task_id = ? AND created_at >= ? ORDER BY id ASC""",
        (task_id, logical_day_start(first, tz).astimezone(timezone.utc).isoformat()),
    ).fetchall()
    ended: dict = {}
    for r in rows:
        try:
            day = logical_date(datetime.fromisoformat(r["created_at"]), tz)
        except ValueError:
            continue  # a malformed timestamp from an old row only loses that event
        if r["event_type"] == "completed":
            ended[day] = "done"
        elif r["event_type"] == "state_changed":
            payload = json.loads(r["payload"]) if r["payload"] else {}
            ended[day] = _heat_status(payload.get("to"))
        elif r["event_type"] == "dropped":
            ended[day] = "not_started"

    try:
        born = logical_date(datetime.fromisoformat(task["created_at"]), tz)
    except ValueError:
        born = first  # unreadable creation time: treat the whole window as lived
    ended[today] = _heat_status(task["state"])

    out = []
    day = first
    while day <= today:
        out.append({"date": day.isoformat(), "status": "absent" if day < born else ended.get(day, "not_started")})
        day += timedelta(days=1)
    return out


@router.patch("/{task_id}")
def update_task(task_id: int, body: TaskUpdate, user: CurrentUser, conn: sqlite3.Connection = Depends(db_dep)):
    return apply_task_update(conn, task_id, body, user["id"], "dashboard")


def apply_task_update(conn: sqlite3.Connection, task_id: int, body: TaskUpdate, uid: int, source: Source) -> dict:
    """PATCH semantics for one of `uid`'s tasks. Shared by the API route and
    the Discord bot and the MCP server; `source` goes into every event it logs, so the event log
    shows where each change came from. Events from before this was recorded
    have no source, or "manual" on promoted/deferred (always the dashboard)."""
    write_lock(conn)
    task = fetch_task(conn, task_id, uid)
    fields = body.model_dump(exclude_unset=True)
    if not fields:
        return task
    if "board_id" in fields:
        check_board(conn, fields["board_id"], uid)

    sets, params = [], []

    state = fields.pop("state", None)
    if state is not None and state != task["state"]:
        sets.append("state = ?")
        params.append(state)
        if state == "done":
            sets.append("completed_at = ?")
            params.append(now_iso())
            log_event(conn, task_id, "completed", {"recurring": task["recurring"], "source": source})
        elif task["state"] == "done":
            sets.append("completed_at = NULL")
            log_event(conn, task_id, "state_changed", {"from": "done", "to": state, "source": source})
        elif state == "dropped":
            sets.append("today_flag = 0")
            log_event(conn, task_id, "dropped", {"source": source})
        else:
            log_event(conn, task_id, "state_changed", {"from": task["state"], "to": state, "source": source})

    today_flag = fields.pop("today_flag", None)
    if today_flag is not None and today_flag != task["today_flag"]:
        sets.append("today_flag = ?")
        params.append(int(today_flag))
        if today_flag:
            # A manually promoted task is placed like a new today task: the
            # top, below any open today task due sooner. Uses the deadline
            # this same PATCH may be setting.
            sets.append("position = ?")
            params.append(today_insert_position(conn, uid, fields.get("deadline", task["deadline"])))
        log_event(
            conn, task_id,
            "promoted" if today_flag else "deferred",
            {"source": source},
        )

    commitment_at = fields.pop("commitment_at", None)
    if commitment_at is not None and commitment_at != task["commitment_at"]:
        sets.append("commitment_at = ?")
        params.append(commitment_at or None)
        log_event(conn, task_id, "committed", {"at": commitment_at, "source": source})

    for key, value in fields.items():
        sets.append(f"{key} = ?")
        params.append(int(value) if isinstance(value, bool) else value)

    if sets:
        params += [task_id, uid]
        conn.execute(f"UPDATE tasks SET {', '.join(sets)} WHERE id = ? AND user_id = ?", params)
    conn.commit()
    return fetch_task(conn, task_id, uid)


@router.post("/reorder")
def reorder_tasks(body: ReorderRequest, user: CurrentUser, conn: sqlite3.Connection = Depends(db_dep)):
    uid = user["id"]
    if not body.ids:
        return {"ok": True, "count": 0}
    write_lock(conn)
    placeholders = ",".join("?" * len(body.ids))
    rows = conn.execute(
        f"SELECT id, position FROM tasks WHERE user_id = ? AND id IN ({placeholders})", [uid, *body.ids]
    ).fetchall()
    # Another user's id counts as unknown, so nothing is moved and nothing
    # about it is revealed. Duplicates also fail this check.
    if len(rows) != len(body.ids):
        raise HTTPException(status_code=400, detail="Unknown task id in reorder")
    # Reuse the same position slots so tasks outside this view keep their order.
    slots = sorted(r["position"] for r in rows)
    for slot, task_id in zip(slots, body.ids):
        conn.execute("UPDATE tasks SET position = ? WHERE id = ? AND user_id = ?", (slot, task_id, uid))
    conn.commit()
    return {"ok": True, "count": len(body.ids)}
