"""The task tools Claude may call while answering a DM.

They cover the same ground as the MCP server's tools and share their logic
(task_actions.py), which calls the dashboard's own route handlers, so positions, events,
deadline defaults, caps and input bounds behave exactly as they do on the
web. Change a handler and the bot changes with it.

The user is always the account behind the Discord author id, resolved
before the model runs. Nothing the model sends can name a user, so a
message (or a task title written by someone else) can't steer a tool at
another account's data."""
import json
import sqlite3
from datetime import date, datetime
from typing import Optional
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from pydantic import BaseModel, Field, StrictInt, ValidationError

from .. import task_actions
from ..clock import logical_date, logical_today
from ..db import app_timezone
from ..routers import tasks
from ..schemas import EFFORT_HELP, STATE_HELP, Effort
from ..task_actions import EditableState, EffortOrNone, dashboard_backlog, dashboard_today, every_task

# A long backlog would cost tokens on every listing for little benefit; the
# dashboard is the place to browse everything.
MAX_LISTED = 100

TOOLS = [
    {
        "name": "list_tasks",
        "description": (
            "List the user's tasks in dashboard order. 'today' is their today list (including "
            "tasks already done today, plus recurring tasks separately); 'backlog' is the All "
            "tasks list: open tasks not on today, soonest due first. The newest message already "
            "has both of those, so only ask for them when that list was cut short. 'all' is every "
            "task ever, newest first, including done and removed ones: use it to find or bring back "
            "an old task."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"view": {"type": "string", "enum": ["today", "backlog", "all"]}},
            "required": ["view"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_task",
        "description": "One task in full, by id, including its notes.",
        "input_schema": {
            "type": "object",
            "properties": {"task_id": {"type": "integer"}},
            "required": ["task_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_past_day",
        "description": (
            "What was on the user's list when a past day ended. Status is done, not_finished, or "
            "missed (a recurring task not done). For several days, call it once per day."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"day": {"type": "string", "description": "YYYY-MM-DD, before today."}},
            "required": ["day"],
            "additionalProperties": False,
        },
    },
    {
        "name": "add_task",
        "description": (
            "Create a task. Set today=true when the user wants it on today's list (they say today, "
            "tonight, now, or it is due today); otherwise it goes to the backlog. A today task "
            "without a deadline is due 11:59 PM today automatically. Set recurring=true for something "
            "they do every day; daily is the only repeat schedule, and it takes no deadline."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "Short task title, at most 500 characters."},
                "today": {"type": "boolean"},
                "deadline": {
                    "type": "string",
                    "description": "Local Eastern time as YYYY-MM-DDTHH:MM, or a bare YYYY-MM-DD. No offset.",
                },
                "effort": {
                    "type": "string",
                    "enum": ["short", "medium", "long"],
                    "description": (
                        f"{EFFORT_HELP} Use the user's value if they gave one, otherwise your own estimate. "
                        "Don't ask about it or mention your estimate in the reply."
                    ),
                },
                "recurring": {"type": "boolean"},
                "notes": {"type": "string", "description": "Extra details, links or context the user gave."},
            },
            "required": ["title", "today", "effort"],
            "additionalProperties": False,
        },
    },
    {
        "name": "update_task",
        "description": (
            "Change one of the user's tasks, by id: rename it, set its state, deadline, effort or notes, "
            "make it repeat daily, or move it on or off today. Pass only what changes; the rest stays."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "task_id": {"type": "integer"},
                "title": {"type": "string"},
                "state": {
                    "type": "string",
                    "enum": ["not_started", "in_progress", "blocked", "done"],
                    "description": f"{STATE_HELP} not_started reopens a finished or removed task.",
                },
                "today": {
                    "type": "boolean",
                    "description": "true moves it to today's list, false back to All tasks.",
                },
                "recurring": {
                    "type": "boolean",
                    "description": (
                        "true repeats it every day and puts it on today; false makes it a one-off, still on today."
                    ),
                },
                "deadline": {
                    "type": "string",
                    "description": (
                        "Local Eastern time as YYYY-MM-DDTHH:MM, or a bare YYYY-MM-DD. An empty string clears it."
                    ),
                },
                "effort": {
                    "type": "string",
                    "enum": ["short", "medium", "long", "none"],
                    "description": f"{EFFORT_HELP} none clears it.",
                },
                "notes": {
                    "type": "string",
                    "description": (
                        "Replaces the existing notes, so to add to a task that has notes, read them with get_task "
                        "first and pass the combined text. An empty string clears them."
                    ),
                },
            },
            "required": ["task_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "reorder_today",
        "description": (
            "Set the priority of today's tasks: the given ones move to the top in this order, and the rest "
            "keep their order below. Pass unfinished tasks from today's list, or recurring ones, but not both; "
            "they are separate sections."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "task_ids": {
                    "type": "array", "items": {"type": "integer"}, "description": "Most important first.",
                },
            },
            "required": ["task_ids"],
            "additionalProperties": False,
        },
    },
    {
        "name": "complete_task",
        "description": "Mark one of the user's tasks as done, by id.",
        "input_schema": {
            "type": "object",
            "properties": {"task_id": {"type": "integer"}},
            "required": ["task_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "remove_task",
        "description": (
            "Remove one of the user's tasks, by id, when they want it gone without doing it "
            "(remove, delete, drop, cancel, never mind). It leaves every list. Use complete_task "
            "instead when they finished it."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"task_id": {"type": "integer"}},
            "required": ["task_id"],
            "additionalProperties": False,
        },
    },
]


def _clock_time(dt: datetime) -> str:
    return f"{dt.hour % 12 or 12}:{dt.minute:02d}{'am' if dt.hour < 12 else 'pm'}"


def relative_day(d: date, today: date) -> str:
    n = (d - today).days
    if n == 0:
        return "today"
    if n == 1:
        return "tomorrow"
    if n == -1:
        return "yesterday"
    return f"in {n} days" if n > 0 else f"{-n} days ago"


def deadline_label(deadline: str, tz: ZoneInfo, now: datetime | None = None) -> str:
    """A deadline spelled out for the model: weekday, date, time, and how far
    away it is, like "Tue 10/27 11:59pm (in 2 days)". The model was asked to
    derive weekdays and "tomorrow" from raw strings and got them wrong, so
    all date math happens here. Days are logical days (the 4am boundary), as
    everywhere else in the app."""
    local_now = (now or datetime.now(tz)).astimezone(tz).replace(tzinfo=None)
    today = logical_date(local_now, tz)
    try:
        if "T" in deadline:
            at = datetime.fromisoformat(deadline)
            # Deadlines are naive local strings; one with an offset (allowed
            # by the API) is shown in local time like the rest.
            if at.tzinfo is not None:
                at = at.astimezone(tz).replace(tzinfo=None)
            # Shown with its calendar date, but "today"/"tomorrow" follow
            # the logical day: 1am Monday is still Sunday night.
            shown_day, day, time, overdue = at.date(), logical_date(at, tz), _clock_time(at), at < local_now
        else:
            shown_day = day = date.fromisoformat(deadline)
            time, overdue = None, day < today
    except ValueError:
        return f"due {deadline}"
    shown = f"{shown_day:%a} {shown_day.month}/{shown_day.day}"
    if shown_day.year != today.year:
        shown += f"/{shown_day.year}"
    relative = "tonight" if day == today and shown_day != day else relative_day(day, today)
    when = relative + (", overdue" if overdue else "")
    return f"due {shown}" + (f" {time}" if time else "") + f" ({when})"


def _tz(conn: sqlite3.Connection) -> ZoneInfo:
    return ZoneInfo(app_timezone(conn))


def _done_label(utc_iso: str, tz: ZoneInfo) -> str:
    """When a task was finished, spelled out like a deadline label."""
    at = datetime.fromisoformat(utc_iso).astimezone(tz)
    day = relative_day(logical_date(at, tz), logical_today(tz))
    return f"{at:%a} {at.month}/{at.day} {_clock_time(at)} ({day})"


def _brief(task: dict, tz: ZoneInfo) -> dict:
    out = {"id": task["id"], "title": task["title"], "state": task["state"], "today": task["today_flag"]}
    # A recurring task may keep a deadline from before it repeated. The
    # dashboard doesn't show it, and here it would read as overdue.
    if task["deadline"] and not task["recurring"]:
        out["deadline"] = deadline_label(task["deadline"], tz)
    if task["recurring"]:
        out |= {"recurring": True, "streak": task["streak"]}
    if task["effort"]:
        out["effort"] = task["effort"]
    if task["completed_at"]:
        out["completed"] = _done_label(task["completed_at"], tz)
    # Notes can be 10,000 characters each, so lists only say they exist.
    if task["notes"]:
        out["has_notes"] = True
    return out


def _list(conn: sqlite3.Connection, user: dict, args: dict) -> dict:
    view, tz = args.get("view"), _tz(conn)
    if view not in ("today", "backlog", "all"):
        return {"error": "view must be 'today', 'backlog' or 'all'"}
    if view != "today":
        rows = dashboard_backlog(conn, user) if view == "backlog" else every_task(conn, user)
        return {"view": view, "tasks": [_brief(t, tz) for t in rows[:MAX_LISTED]], "total": len(rows)}
    regular, recurring = dashboard_today(conn, user)
    return {
        "view": view,
        "tasks": [_brief(t, tz) for t in regular[:MAX_LISTED]],
        "done": sum(t["state"] == "done" for t in regular + recurring),
        "total": len(regular) + len(recurring),
        "recurring": [_brief(t, tz) for t in recurring],
    }


def task_snapshot(conn: sqlite3.Connection, user: dict, now: datetime | None = None) -> tuple[str, list[str]]:
    """The user's lists in dashboard order, one task per line, sent with
    each message, plus every title in it. Having them up front saves a
    list_tasks round trip on most messages, which is most of the bot's
    latency."""
    regular, recurring = dashboard_today(conn, user)
    backlog = dashboard_backlog(conn, user)
    tz = _tz(conn)

    def line(t: dict) -> str:
        # Titles are JSON-quoted so a newline or bracket in one can't pass
        # for another line of the list.
        parts = [f"id {t['id']}: {json.dumps(t['title'])}"]
        if t["state"] != "not_started":
            parts.append(t["state"])
        if t["deadline"] and not t["recurring"]:
            parts.append(deadline_label(t["deadline"], tz, now))
        if t["effort"]:
            parts.append(f"{t['effort']} effort")
        if t["recurring"]:
            parts.append(f"streak {t['streak']}")
        if t["notes"]:
            parts.append("has notes")
        return "- " + ", ".join(parts)

    # Counted here, not left to the model, so "done x/y" is always right.
    # One number for everything on today; a count per section gave the model
    # two to choose between, and it mixed them up.
    on_today = regular + recurring
    finished = sum(t["state"] == "done" for t in on_today)
    sections = [
        ("Today:", "Today: (empty)", regular),
        ("Recurring, also on today:", None, recurring),
        ("All tasks (open, not on today), soonest due first:", "All tasks: (empty)", backlog),
    ]
    out, room, hidden = [f"Finished today: {finished} of {len(on_today)}"], MAX_LISTED, 0
    for header, empty, rows in sections:
        if not rows:
            if empty:
                out.append(empty)
            continue
        out.append(header)
        out += [line(t) for t in rows[:room]]
        hidden += max(len(rows) - room, 0)
        room = max(room - len(rows), 0)
    if hidden:
        out.append(f"({hidden} more not shown; call list_tasks to see them)")
    return "\n".join(out), [t["title"] for t in on_today + backlog]


# The API doesn't check a tool call against its schema, so arguments are
# validated here. A ValidationError becomes an error result in run_tool.
class _TaskId(BaseModel):
    task_id: StrictInt


class _AddArgs(BaseModel):
    title: str
    today: bool = False
    deadline: Optional[str] = None
    recurring: bool = False
    effort: Optional[Effort] = None
    notes: Optional[str] = None


class _UpdateArgs(_TaskId):
    title: Optional[str] = None
    state: Optional[EditableState] = None
    today: Optional[bool] = None
    recurring: Optional[bool] = None
    deadline: Optional[str] = None
    effort: Optional[EffortOrNone] = None
    notes: Optional[str] = None


class _ReorderArgs(BaseModel):
    task_ids: list[StrictInt] = Field(min_length=1, max_length=500)


class _DayArgs(BaseModel):
    day: str


def _get(conn: sqlite3.Connection, user: dict, args: dict) -> dict:
    task = tasks.fetch_task(conn, _TaskId(**args).task_id, user["id"])
    return {**_brief(task, _tz(conn)), "notes": task["notes"]}


def _past_day(conn: sqlite3.Connection, user: dict, args: dict) -> dict:
    return task_actions.past_day(conn, user, _tz(conn), _DayArgs(**args).day)


def _add(conn: sqlite3.Connection, user: dict, args: dict) -> dict:
    # An empty optional field means the model had nothing for it.
    given = _AddArgs(**{k: v for k, v in args.items() if v not in (None, "")})
    tz = _tz(conn)
    return {"created": _brief(task_actions.create(conn, user, tz, "discord", **given.model_dump()), tz)}


def _update(conn: sqlite3.Connection, user: dict, args: dict) -> dict:
    tz = _tz(conn)
    task = task_actions.update(conn, user, tz, "discord", **_UpdateArgs(**args).model_dump())
    return {"updated": _brief(task, tz)}


def _complete(conn: sqlite3.Connection, user: dict, args: dict) -> dict:
    tz = _tz(conn)
    task = task_actions.update(conn, user, tz, "discord", _TaskId(**args).task_id, state="done")
    return {"completed": _brief(task, tz)}


def _remove(conn: sqlite3.Connection, user: dict, args: dict) -> dict:
    task = task_actions.drop(conn, user, "discord", _TaskId(**args).task_id)
    return {"removed": _brief(task, _tz(conn))}


def _reorder(conn: sqlite3.Connection, user: dict, args: dict) -> dict:
    return task_actions.reorder_today(conn, user, _ReorderArgs(**args).task_ids)


_HANDLERS = {
    "list_tasks": _list,
    "get_task": _get,
    "get_past_day": _past_day,
    "add_task": _add,
    "update_task": _update,
    "complete_task": _complete,
    "remove_task": _remove,
    "reorder_today": _reorder,
}


def run_tool(conn: sqlite3.Connection, user: dict, name: str, args: dict) -> dict:
    """Run one tool for `user`. Failures come back as {"error": ...} for the
    model to relay; another user's task reads as not found, like on the API."""
    handler = _HANDLERS.get(name)
    if handler is None:
        return {"error": f"unknown tool {name}"}
    try:
        return handler(conn, user, args)
    except HTTPException as e:
        return {"error": e.detail}
    except ValidationError as e:
        problems = "; ".join(f"{'.'.join(map(str, err['loc']))}: {err['msg']}" for err in e.errors())
        return {"error": f"invalid input: {problems}"}
