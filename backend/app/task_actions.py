"""Task operations shared by the two model-facing surfaces, the MCP server
and the Discord bot, so both can do the same things under the same rules.

These sit on top of the dashboard's own handlers and add what a model needs:
forgiving deadline formats, "none" or an empty string to clear a field, and
clear refusals for combinations the dashboard's controls never offer.
Problems are raised as HTTPExceptions, which each surface turns into an
error its model can read."""
import sqlite3
from datetime import date, datetime
from typing import Literal, Optional
from zoneinfo import ZoneInfo

from fastapi import HTTPException

from .db import write_lock
from .routers import misc, tasks
from .schemas import Effort, ReorderRequest, Source, TaskCreate, TaskUpdate

# "dropped" is left out: removing has its own tool on both surfaces.
EditableState = Literal["not_started", "in_progress", "blocked", "done"]
EffortOrNone = Literal["short", "medium", "long", "none"]


def dashboard_today(conn: sqlite3.Connection, user: dict) -> tuple[list[dict], list[dict]]:
    """Today's list in the dashboard's display order: regular tasks by
    position with finished ones sunk to the bottom, and recurring tasks as
    their own section. Mirrors `regular`/`recurring` in frontend
    src/app/page.tsx; change both together."""
    rows = tasks.list_tasks(user=user, view="today", board_id=None, conn=conn)
    regular = [t for t in rows if not t["recurring"]]
    regular = [t for t in regular if t["state"] != "done"] + [t for t in regular if t["state"] == "done"]
    return regular, [t for t in rows if t["recurring"]]


def dashboard_backlog(conn: sqlite3.Connection, user: dict) -> list[dict]:
    """The dashboard's All tasks column: open tasks not on today, soonest
    deadline first, then undated ones in position order. Mirrors `backlog`
    in frontend src/app/page.tsx, which compares the naive local deadline
    strings lexically; the stable sort keeps position order for ties."""
    rows = tasks.list_tasks(user=user, view="backlog", board_id=None, conn=conn)
    rows = [t for t in rows if not t["recurring"] and not t["today_flag"]]
    return sorted(rows, key=lambda t: (t["deadline"] is None, t["deadline"] or ""))


def every_task(conn: sqlite3.Connection, user: dict) -> list[dict]:
    """Every task ever, newest first, including done and dropped ones."""
    rows = tasks.list_tasks(user=user, view="all", board_id=None, conn=conn)
    return sorted(rows, key=lambda t: t["id"], reverse=True)


def local_time(utc_iso: str, tz: ZoneInfo) -> str:
    """A system timestamp in Eastern time. In UTC an evening finish reads as
    the next day."""
    return datetime.fromisoformat(utc_iso).astimezone(tz).strftime("%Y-%m-%dT%H:%M")


def local_deadline(value: Optional[str], tz: ZoneInfo) -> Optional[str]:
    """Deadlines are stored as naive Eastern strings whose lexical order is
    chronological. Models often add seconds or an offset, so convert to the
    stored format. Anything unparseable goes through as is for the schema to
    reject with a proper message."""
    if not value or len(value) == 10:
        return value or None
    try:
        at = datetime.fromisoformat(value)
        if at.tzinfo is not None:
            at = at.astimezone(tz)
        return at.strftime("%Y-%m-%dT%H:%M")
    except (ValueError, OverflowError):
        return value


def create(
    conn: sqlite3.Connection, user: dict, tz: ZoneInfo, source: Source, *, title: str, today: bool = False,
    deadline: Optional[str] = None, recurring: bool = False, effort: Optional[Effort] = None,
    notes: Optional[str] = None,
) -> dict:
    if recurring and deadline:
        raise HTTPException(400, "Recurring tasks repeat every day and can't have a deadline.")
    body = TaskCreate(
        title=title, today=today, deadline=local_deadline(deadline, tz),
        recurring=recurring, effort=effort, notes=notes or None, source=source,
    )
    return tasks.create_task(body, user, conn)


def update(
    conn: sqlite3.Connection, user: dict, tz: ZoneInfo, source: Source, task_id: int, *,
    title: Optional[str] = None, state: Optional[EditableState] = None, today: Optional[bool] = None,
    recurring: Optional[bool] = None, deadline: Optional[str] = None, effort: Optional[EffortOrNone] = None,
    notes: Optional[str] = None,
) -> dict:
    fields: dict = {"title": title, "state": state, "today_flag": today, "recurring": recurring, "effort": effort}
    fields = {k: v for k, v in fields.items() if v is not None}
    # Null means "omitted" to a model, so clearing is "none" or an empty
    # string, stored as null like the dashboard does.
    if effort == "none":
        fields["effort"] = None
    if deadline is not None:
        fields["deadline"] = local_deadline(deadline, tz)
    if notes is not None:
        fields["notes"] = notes or None
    # Recurring tasks are always on today: one that isn't would show in
    # neither list until the next rollover.
    repeats = recurring
    if repeats is None:
        repeats = tasks.fetch_task(conn, task_id, user["id"])["recurring"]
    if repeats and today is False:
        raise HTTPException(400, "Recurring tasks always stay on today's list.")
    if repeats and deadline:
        raise HTTPException(400, "Recurring tasks repeat every day and can't have a deadline.")
    if recurring:
        fields["today_flag"] = True
    return tasks.apply_task_update(conn, task_id, TaskUpdate(**fields), user["id"], source)


def drop(conn: sqlite3.Connection, user: dict, source: Source, task_id: int) -> dict:
    """The dashboard's Drop: the task leaves every list, but its row and
    events stay so day history still shows what happened."""
    return tasks.apply_task_update(conn, task_id, TaskUpdate(state="dropped"), user["id"], source)


def reorder_today(conn: sqlite3.Connection, user: dict, task_ids: list[int]) -> dict:
    """Move the given tasks to the top of their section, in this order."""
    # Locked before reading the current order, so a change made on the
    # dashboard meanwhile can't be overwritten with a stale one.
    write_lock(conn)
    regular, recurring = dashboard_today(conn, user)
    # Finished tasks only sink for display and keep their stored
    # position, so they stay out of reorders, as on the dashboard.
    sections = [t["id"] for t in regular if t["state"] != "done"], [t["id"] for t in recurring]
    wanted = set(task_ids)
    section = next((ids for ids in sections if wanted <= set(ids)), None)
    if section is None:
        raise HTTPException(400, "Every id must be an open task on today's list, or every id a recurring task.")
    if len(wanted) != len(task_ids):
        raise HTTPException(400, "A task id is listed twice.")
    order = task_ids + [i for i in section if i not in wanted]
    tasks.reorder_tasks(ReorderRequest(ids=order), user, conn)
    titles = {t["id"]: t["title"] for t in regular + recurring}
    return {"order": [{"id": i, "title": titles[i]} for i in order]}


def past_day(conn: sqlite3.Connection, user: dict, tz: ZoneInfo, day: str) -> dict:
    """What was on the list when a past day ended."""
    history = misc.day_history(day, user, conn)["tasks"]
    out = []
    for t in history:
        item = {"id": t["id"], "title": t["title"], "status": t["status"]}
        if t["recurring"]:
            item["recurring"] = True
        if t["effort"]:
            item["effort"] = t["effort"]
        if t["completed_at"]:
            item["completed_at"] = local_time(t["completed_at"], tz)
        out.append(item)
    return {
        "day": date.fromisoformat(day).strftime("%A %Y-%m-%d"),
        "done": sum(t["status"] == "done" for t in history),
        "total": len(history),
        "tasks": out,
    }
