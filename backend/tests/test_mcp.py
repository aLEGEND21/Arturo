"""The MCP server: keys, isolation between users, and that its tools behave
like the dashboard. Requests go through the real HTTP endpoint."""
import json
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.routing import Route

from app import mcp_server
from app.auth import APP_URL
from app.clock import logical_day_start, logical_today


@pytest.fixture
def http():
    """The endpoint with only its own lifespan running. The app's would also
    start the scheduler and the bot."""
    @asynccontextmanager
    async def lifespan(_app):
        async with mcp_server.endpoint.run():
            yield

    mcp_server.endpoint._usage.clear()
    app = FastAPI(lifespan=lifespan, routes=[Route("/mcp", endpoint=mcp_server.endpoint)])
    with TestClient(app) as client:
        yield client


def new_key(client) -> str:
    res = client.post("/api/mcp-key")
    assert res.status_code == 201
    return res.json()["key"]


def rpc(http, key, method, params=None):
    headers = {"Accept": "application/json, text/event-stream"}
    if key is not None:
        headers["Authorization"] = f"Bearer {key}"
    return http.post(
        "/mcp", headers=headers, json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}
    )


def call(http, key, tool, **args):
    res = rpc(http, key, "tools/call", {"name": tool, "arguments": args})
    assert res.status_code == 200, res.text
    result = res.json()["result"]
    text = result["content"][0]["text"]
    return {"error": text} if result.get("isError") else json.loads(text)


# --- keys ---

def test_key_is_shown_once_and_only_its_hash_is_stored(alice, db):
    assert alice.get("/api/mcp-key").json() is None
    key = new_key(alice)
    info = alice.get("/api/mcp-key").json()
    assert info["hint"] == key[-4:]
    assert set(info) == {"hint", "created_at"}
    assert key not in str([tuple(r) for r in db.execute("SELECT * FROM mcp_keys")])


def test_requests_without_a_valid_key_are_refused(http, alice):
    session = alice.cookies.get("arturo_session")
    for key in (None, "", "arturo_nope", session):
        assert rpc(http, key, "tools/list").status_code == 401
    # The dashboard's cookie is not a way in.
    http.cookies.set("arturo_session", session)
    assert rpc(http, None, "tools/list").status_code == 401


def test_app_serves_the_endpoint_and_key_does_not_open_the_api(alice, anon):
    key = new_key(alice)
    assert anon.post("/mcp", json={}).status_code == 401
    assert anon.get("/api/tasks", headers={"Authorization": f"Bearer {key}"}).status_code == 401


def test_regenerating_replaces_only_your_own_key(http, alice, bob, db):
    old, bobs = new_key(alice), new_key(bob)
    new = new_key(alice)
    assert rpc(http, old, "tools/list").status_code == 401
    assert rpc(http, new, "tools/list").status_code == 200
    assert rpc(http, bobs, "tools/list").status_code == 200
    assert db.execute("SELECT COUNT(*) FROM mcp_keys").fetchone()[0] == 2


def test_rate_limit_is_per_user(http, alice, bob, monkeypatch):
    # A frozen clock keeps the test off a minute boundary.
    monkeypatch.setattr(mcp_server.time, "monotonic", lambda: 0.0)
    monkeypatch.setattr(mcp_server, "MAX_REQUESTS_PER_MINUTE", 2)
    a, b = new_key(alice), new_key(bob)
    assert [rpc(http, a, "tools/list").status_code for _ in range(3)] == [200, 200, 429]
    assert rpc(http, b, "tools/list").status_code == 200


# --- tools ---

def test_handshake_and_tool_list(http, alice):
    key = new_key(alice)
    init = rpc(http, key, "initialize", {
        "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"},
    })
    info = init.json()["result"]["serverInfo"]
    assert info["name"] == "Arturo"
    assert info["icons"] == [
        {"src": f"{APP_URL}/icons/icon-512.png", "mimeType": "image/png", "sizes": ["512x512"]}
    ]
    tools = {t["name"]: t for t in rpc(http, key, "tools/list").json()["result"]["tools"]}
    assert set(tools) == {"get_today", "list_tasks", "get_past_day", "create_task", "update_task", "reorder_today", "drop_task"}
    assert tools["get_today"]["annotations"]["readOnlyHint"] is True
    assert tools["drop_task"]["annotations"]["destructiveHint"] is True
    # Nothing lets the model name a user.
    assert not any("user" in p for t in tools.values() for p in t["inputSchema"]["properties"])


def test_effort_is_explained_to_the_model(http, alice):
    """In the parameters too, because clients may drop the instructions."""
    key = new_key(alice)
    tools = {t["name"]: t for t in rpc(http, key, "tools/list").json()["result"]["tools"]}
    for name in ("create_task", "update_task"):
        effort = tools[name]["inputSchema"]["properties"]["effort"]
        assert mcp_server.EFFORT_SCALE in effort["description"]
    assert mcp_server.EFFORT_SCALE in mcp_server.mcp.instructions


def test_another_users_tasks_are_invisible(http, alice, bob):
    theirs = alice.post("/api/tasks", json={"title": "alice secret", "today": True}).json()
    key = new_key(bob)
    assert call(http, key, "get_today")["tasks"] == []
    assert call(http, key, "list_tasks", view="all") == {"total": 0, "tasks": []}
    for tool, args in (("update_task", {"title": "x"}), ("update_task", {"today": False}), ("drop_task", {})):
        assert "Task not found" in call(http, key, tool, task_id=theirs["id"], **args)["error"]
    assert alice.get(f"/api/tasks/{theirs['id']}").json() == theirs


def test_create_matches_the_dashboard(http, alice):
    key = new_key(alice)
    made = call(http, key, "create_task", title="essay", today=True, effort="long", notes="intro first")
    assert (made["effort"], made["notes"], made["on_today"]) == ("long", "intro first", True)
    assert made["deadline"].endswith("T23:59")
    today = call(http, key, "get_today")
    assert [t["id"] for t in today["tasks"]] == [made["id"]]
    assert (today["done"], today["total"]) == (0, 1)
    events = alice.get(f"/api/tasks/{made['id']}/events").json()
    assert {e["payload"]["source"] for e in events} == {"mcp"}


def test_update_changes_only_what_is_passed(http, alice):
    key = new_key(alice)
    tid = call(http, key, "create_task", title="old", deadline="2099-01-02", effort="short", notes="n")["id"]
    out = call(http, key, "update_task", task_id=tid, title="new", effort="medium")
    assert (out["title"], out["effort"], out["deadline"], out["notes"]) == ("new", "medium", "2099-01-02", "n")
    call(http, key, "update_task", task_id=tid, deadline="", notes="", effort="none")
    task = alice.get(f"/api/tasks/{tid}").json()
    assert (task["deadline"], task["notes"], task["effort"]) == (None, None, None)
    assert call(http, key, "update_task", task_id=tid, today=True)["on_today"] is True
    assert call(http, key, "update_task", task_id=tid, state="done")["completed_at"]
    assert call(http, key, "get_today")["done"] == 1


def test_drop_keeps_the_task_in_history(http, alice):
    key = new_key(alice)
    tid = call(http, key, "create_task", title="never mind")["id"]
    assert call(http, key, "drop_task", task_id=tid)["state"] == "dropped"
    assert call(http, key, "list_tasks")["tasks"] == []
    assert call(http, key, "list_tasks", view="all")["tasks"][0]["id"] == tid


def test_deadlines_are_stored_as_naive_eastern_time(http, alice):
    key = new_key(alice)
    for given, stored in (
        ("2099-07-01T17:00", "2099-07-01T17:00"),
        ("2099-07-01T17:00:30", "2099-07-01T17:00"),
        ("2099-07-01T21:00:00Z", datetime(2099, 7, 1, 21, tzinfo=ZoneInfo("UTC"))
            .astimezone(ZoneInfo("America/New_York")).strftime("%Y-%m-%dT%H:%M")),
        ("2099-07-01", "2099-07-01"),
    ):
        assert call(http, key, "create_task", title="t", deadline=given)["deadline"] == stored


def test_bad_input_is_explained_not_raised(http, alice):
    key = new_key(alice)
    assert "deadline" in call(http, key, "create_task", title="t", deadline="next friday")["error"]
    assert "title" in call(http, key, "create_task", title="")["error"]
    assert "limit" in call(http, key, "list_tasks", limit=0)["error"]
    daily = alice.post("/api/tasks", json={"title": "gym", "recurring": True}).json()
    assert "Recurring" in call(http, key, "update_task", task_id=daily["id"], today=False)["error"]


def test_recurring_tasks_can_be_created(http, alice):
    key = new_key(alice)
    made = call(http, key, "create_task", title="stretch", recurring=True)
    assert (made["recurring"], made["streak"], made["on_today"]) == (True, 0, True)
    today = call(http, key, "get_today")
    assert (today["tasks"], [t["id"] for t in today["recurring"]]) == ([], [made["id"]])
    assert "deadline" in call(http, key, "create_task", title="t", recurring=True, deadline="2099-01-01")["error"]
    assert "deadline" in call(http, key, "update_task", task_id=made["id"], deadline="2099-01-01")["error"]


def test_a_backlog_task_can_start_and_stop_recurring(http, alice):
    key = new_key(alice)
    tid = call(http, key, "create_task", title="read", deadline="2099-01-01")["id"]
    out = call(http, key, "update_task", task_id=tid, recurring=True)
    # On today at once, or it would be in neither list until the rollover.
    assert (out["recurring"], out["on_today"], "due" in out) == (True, True, False)
    assert "Recurring" in call(http, key, "update_task", task_id=tid, recurring=True, today=False)["error"]
    out = call(http, key, "update_task", task_id=tid, recurring=False, today=False)
    assert ("recurring" in out, out["on_today"], out["deadline"]) == (False, False, "2099-01-01")


def test_reorder_sets_todays_priority(http, alice, bob):
    key = new_key(alice)

    def today(section="tasks"):
        return [t["title"] for t in call(http, key, "get_today")[section]]

    ids = {t: call(http, key, "create_task", title=t, today=True)["id"] for t in ("a", "b", "c", "finished")}
    backlog = call(http, key, "create_task", title="later")["id"]
    daily = [call(http, key, "create_task", title=t, recurring=True)["id"] for t in ("gym", "read")]
    call(http, key, "update_task", task_id=ids["finished"], state="done")
    call(http, key, "reorder_today", task_ids=[ids["a"], ids["b"], ids["c"]])
    assert today() == ["a", "b", "c", "finished"]

    # Only the named tasks move; the rest keep their order below.
    out = call(http, key, "reorder_today", task_ids=[ids["c"]])
    assert [t["title"] for t in out["order"]] == ["c", "a", "b"]
    assert today() == ["c", "a", "b", "finished"]
    call(http, key, "reorder_today", task_ids=daily[::-1])
    assert today("recurring") == ["read", "gym"]

    theirs = bob.post("/api/tasks", json={"title": "bob", "today": True}).json()["id"]
    for bad in ([ids["a"], daily[0]], [backlog], [ids["finished"]], [theirs]):
        assert "Every id" in call(http, key, "reorder_today", task_ids=bad)["error"]
    assert "twice" in call(http, key, "reorder_today", task_ids=[ids["a"], ids["a"]])["error"]
    assert today() == ["c", "a", "b", "finished"]


def test_past_days_can_be_read(http, alice, bob, db):
    key = new_key(alice)
    done = call(http, key, "create_task", title="essay", today=True, effort="long")["id"]
    call(http, key, "create_task", title="laundry", today=True)
    call(http, key, "create_task", title="gym", recurring=True)
    call(http, key, "update_task", task_id=done, state="done")
    # As if it all happened at 9pm yesterday, which is already today in UTC.
    tz = ZoneInfo("America/New_York")
    day = logical_today(tz) - timedelta(days=1)
    at = logical_day_start(day, tz).replace(hour=21).astimezone(ZoneInfo("UTC")).isoformat()
    db.execute("UPDATE task_events SET created_at = ?", (at,))
    db.execute("UPDATE tasks SET completed_at = ? WHERE id = ?", (at, done))
    db.commit()

    out = call(http, key, "get_past_day", day=day.isoformat())
    assert (out["day"], out["done"], out["total"]) == (f"{day:%A %Y-%m-%d}", 1, 3)
    assert {t["title"]: t["status"] for t in out["tasks"]} == {
        "essay": "done", "laundry": "not_finished", "gym": "missed",
    }
    assert out["tasks"][0]["completed_at"] == f"{day}T21:00"
    listed = {t["id"]: t for t in call(http, key, "list_tasks", view="all")["tasks"]}
    assert listed[done]["completed_at"] == f"{day}T21:00"

    assert call(http, new_key(bob), "get_past_day", day=day.isoformat())["tasks"] == []
    today = logical_today(tz).isoformat()
    assert "past days" in call(http, key, "get_past_day", day=today)["error"]
    assert "YYYY-MM-DD" in call(http, key, "get_past_day", day="yesterday")["error"]


def test_list_limit_reports_the_total(http, alice):
    key = new_key(alice)
    for i in range(3):
        alice.post("/api/tasks", json={"title": f"t{i}"})
    out = call(http, key, "list_tasks", limit=2)
    assert (out["total"], len(out["tasks"])) == (3, 2)
