from __future__ import annotations

import json
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from jarvis import secrets
from jarvis.brain.replies import reply
from jarvis.brain.types import ModelReply, ToolCall
from jarvis.config import JarvisConfig, SafetyConfig
from jarvis.server.app import create_app
from jarvis.storage.db import open_database
from tests.fakes import FakeChatModel, text_reply, tool_reply

TOKEN = "test-token-123"
KEY = "AIzaSyA1234567890abcdefghijklmnopqrstuv"


class Factory:
    """Stands in for the Gemini model factory and remembers every model it made."""

    def __init__(self, replies: list[ModelReply | Exception] | None = None) -> None:
        self.replies = list(replies or [])
        self.made: list[tuple[str, str, FakeChatModel]] = []

    def __call__(self, key: str, key_type: str) -> FakeChatModel:
        model = FakeChatModel([])
        model.replies = self.replies  # one script, shared by every model made
        self.made.append((key, key_type, model))
        return model


def make_app(tmp_path: Path, factory: Factory | None = None, config: JarvisConfig | None = None) -> FastAPI:
    return create_app(config or JarvisConfig(), TOKEN, db_path=tmp_path / "j.db",
                      model_factory=factory or Factory())


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    with TestClient(make_app(tmp_path)) as test_client:
        yield test_client


def _auth(ws: Any, token: str = TOKEN) -> dict[str, Any]:
    ws.send_text(json.dumps({"type": "auth", "id": "1", "payload": {"token": token}}))
    return dict(json.loads(ws.receive_text()))


def _send(ws: Any, kind: str, payload: dict[str, Any], event_id: str = "9") -> None:
    ws.send_text(json.dumps({"type": kind, "id": event_id, "payload": payload}))


def collect_until(ws: Any, done: Any, limit: int = 60) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    while len(events) < limit:
        events.append(json.loads(ws.receive_text()))
        if done(events[-1]):
            return events
    raise AssertionError(f"no matching event in {[e['type'] for e in events]}")


def collect_until_idle(ws: Any) -> list[dict[str, Any]]:
    return collect_until(ws, lambda e: e["type"] == "state_changed" and e["payload"]["state"] == "idle")


def _ready(ws: Any) -> None:
    """Sign in and read the opening messages: the idle state, then the usage line (a key is saved)."""
    _auth(ws)
    assert json.loads(ws.receive_text())["payload"]["state"] == "idle"
    assert json.loads(ws.receive_text())["type"] == "usage_updated"


def test_health(client: TestClient) -> None:
    body = client.get("/health").json()
    assert body["status"] == "ok"


def test_ws_rejects_bad_token(client: TestClient) -> None:
    with client.websocket_connect("/ws") as ws:
        ws.send_text(json.dumps({"type": "auth", "id": "1", "payload": {"token": "wrong"}}))
        with pytest.raises(WebSocketDisconnect) as info:
            ws.receive_text()
        assert info.value.code == 4401


def test_ws_rejects_non_auth_first_message(client: TestClient) -> None:
    with client.websocket_connect("/ws") as ws:
        ws.send_text(json.dumps({"type": "user_text", "id": "1", "payload": {"text": "hi"}}))
        with pytest.raises(WebSocketDisconnect):
            ws.receive_text()


def test_ws_auth_ok_and_initial_state(client: TestClient) -> None:
    with client.websocket_connect("/ws") as ws:
        ok = _auth(ws)
        assert ok["type"] == "auth_ok"
        assert (ok["payload"]["has_api_key"], ok["payload"]["key_type"]) == (False, "free")
        state = json.loads(ws.receive_text())
        assert state["type"] == "state_changed" and state["payload"]["state"] == "idle"


def test_settings_update_saves_key_and_type(client: TestClient) -> None:
    with client.websocket_connect("/ws") as ws:
        _auth(ws)
        ws.receive_text()
        _send(ws, "settings_update", {"gemini_api_key": f"  {KEY}\n", "key_type": "paid"})
        notes = [json.loads(ws.receive_text()) for _ in range(2)]
        assert {n["payload"]["title"] for n in notes} == {"API key saved", "Key type saved"}
        assert "AIza" not in json.dumps(notes)
    assert secrets.get_secret(secrets.GEMINI_API_KEY) == KEY
    with client.websocket_connect("/ws") as ws:
        payload = _auth(ws)["payload"]
        assert (payload["has_api_key"], payload["key_type"]) == (True, "paid")


def test_empty_key_is_refused(client: TestClient) -> None:
    with client.websocket_connect("/ws") as ws:
        _auth(ws)
        ws.receive_text()
        _send(ws, "settings_update", {"gemini_api_key": "   "})
        err = json.loads(ws.receive_text())
        assert (err["type"], err["payload"]["code"]) == ("error", "bad_key")
    assert not secrets.has_secret(secrets.GEMINI_API_KEY)


def test_unknown_key_type_is_refused(client: TestClient) -> None:
    with client.websocket_connect("/ws") as ws:
        _auth(ws)
        ws.receive_text()
        _send(ws, "settings_update", {"key_type": "gold"})
        assert json.loads(ws.receive_text())["payload"]["code"] == "bad_event"


def test_user_text_without_key_explains_setup(client: TestClient) -> None:
    with client.websocket_connect("/ws") as ws:
        _auth(ws)
        ws.receive_text()
        _send(ws, "user_text", {"text": "hello there"}, "3")
        events = collect_until_idle(ws)
        assert [e["type"] for e in events] == ["state_changed", "assistant_delta", "assistant_done",
                                               "state_changed"]
        assert events[2]["payload"]["text"] == reply("no_key", "en")
        assert events[2]["payload"]["stop_reason"] == "no_key" and events[2]["payload"]["turn_id"] == "3"


def test_quick_command_works_without_key(client: TestClient) -> None:
    with client.websocket_connect("/ws") as ws:
        _auth(ws)
        ws.receive_text()
        _send(ws, "user_text", {"text": "what time is it"})
        done = [e for e in collect_until_idle(ws) if e["type"] == "assistant_done"][0]
        assert done["payload"]["text"].startswith("It's")
        assert done["payload"]["stop_reason"] == "quick_command"


def test_ai_turn_with_fake_model(tmp_path: Path) -> None:
    secrets.set_secret(secrets.GEMINI_API_KEY, KEY)
    factory = Factory([text_reply("Hello from Gemini")])
    with TestClient(make_app(tmp_path, factory)) as client, client.websocket_connect("/ws") as ws:
        assert _auth(ws)["payload"]["has_api_key"] is True
        ws.receive_text()
        assert json.loads(ws.receive_text())["type"] == "usage_updated"  # the usage line shows at once
        _send(ws, "user_text", {"text": "tell me a joke"})
        events = collect_until_idle(ws)
    assert [e for e in events if e["type"] == "assistant_done"][0]["payload"]["text"] == "Hello from Gemini"
    usage = [e for e in events if e["type"] == "usage_updated"][0]["payload"]
    assert usage["key_type"] == "free" and "499 of 500" in usage["summary"]
    assert factory.made[0][:2] == (KEY, "free")
    conn = open_database(tmp_path / "j.db")
    rows = conn.execute("SELECT role, content_json, model FROM messages ORDER BY rowid").fetchall()
    assert [(r["role"], json.loads(r["content_json"])["text"], r["model"]) for r in rows] == [
        ("user", "tell me a joke", None), ("assistant", "Hello from Gemini", "gemini-3.5-flash-lite")]
    assert conn.execute("SELECT COUNT(*) FROM conversations").fetchone()[0] == 1


def test_secrets_are_not_stored_in_the_conversation(tmp_path: Path) -> None:
    secrets.set_secret(secrets.GEMINI_API_KEY, KEY)
    with TestClient(make_app(tmp_path, Factory([text_reply("ok")]))) as client, \
            client.websocket_connect("/ws") as ws:
        _ready(ws)
        _send(ws, "user_text", {"text": "my password=hunter2secret please remember"})
        collect_until_idle(ws)
    stored = open_database(tmp_path / "j.db").execute("SELECT content_json FROM messages").fetchall()
    assert len(stored) == 2 and "hunter2secret" not in json.dumps([r[0] for r in stored])


def test_key_type_change_takes_effect_on_the_next_request(tmp_path: Path) -> None:
    secrets.set_secret(secrets.GEMINI_API_KEY, KEY)
    factory = Factory([text_reply("one"), text_reply("two")])
    with TestClient(make_app(tmp_path, factory)) as client, client.websocket_connect("/ws") as ws:
        _ready(ws)
        _send(ws, "user_text", {"text": "first question"})
        collect_until_idle(ws)
        _send(ws, "settings_update", {"key_type": "paid"})
        collect_until(ws, lambda e: e["type"] == "notification")
        assert json.loads(ws.receive_text())["payload"]["key_type"] == "paid"  # the usage line follows
        _send(ws, "user_text", {"text": "second question"})
        events = collect_until_idle(ws)
    assert [(key, kind) for key, kind, _ in factory.made] == [(KEY, "free"), (KEY, "paid")]
    assert factory.made[0][2].closed
    usage = [e for e in events if e["type"] == "usage_updated"][0]["payload"]
    assert usage["key_type"] == "paid" and usage["summary"].startswith("This month:")


def test_tool_approval_round_trip(tmp_path: Path) -> None:
    notes = tmp_path / "notes.txt"
    notes.write_text("buy milk")
    secrets.set_secret(secrets.GEMINI_API_KEY, KEY)
    factory = Factory([tool_reply(ToolCall("c1", "read_file", {"path": str(notes)})),
                       text_reply("It says buy milk.")])
    config = JarvisConfig(safety=SafetyConfig(allowed_roots=[str(tmp_path)]))
    with TestClient(make_app(tmp_path, factory, config)) as client, client.websocket_connect("/ws") as ws:
        _auth(ws)
        _send(ws, "user_text", {"text": "read notes.txt"})
        before = collect_until(ws, lambda e: e["type"] == "approval_requested")
        card = before[-1]["payload"]
        assert card["tool"] == "read_file" and "free Gemini tier" in card["reason"]
        _send(ws, "approval_response", {"request_id": card["request_id"], "choice": "approve"})
        after = collect_until_idle(ws)
    states = [e["payload"]["state"] for e in before + after if e["type"] == "state_changed"]
    assert states == ["idle", "thinking", "acting", "awaiting_approval", "acting", "thinking", "idle"]
    finished = [e["payload"] for e in after if e["type"] == "tool_finished"][0]
    assert finished["status"] == "ok"
    assert [e for e in after if e["type"] == "assistant_done"][0]["payload"]["text"] == "It says buy milk."


def test_unexpected_failure_reports_internal_error(tmp_path: Path) -> None:
    secrets.set_secret(secrets.GEMINI_API_KEY, KEY)
    with TestClient(make_app(tmp_path, Factory([RuntimeError("boom")]))) as client, \
            client.websocket_connect("/ws") as ws:
        _ready(ws)
        _send(ws, "user_text", {"text": "tell me a story"})
        events = collect_until_idle(ws)
        assert [e["payload"]["code"] for e in events if e["type"] == "error"] == ["internal"]
        assert "boom" not in json.dumps(events)
        states = [e["payload"]["state"] for e in events if e["type"] == "state_changed"]
        assert states[-2:] == ["error", "idle"]
        _send(ws, "user_text", {"text": "what time is it"})  # the session keeps working
        assert any(e["type"] == "assistant_done" for e in collect_until_idle(ws))


def test_due_reminder_reaches_a_window_when_it_connects(tmp_path: Path) -> None:
    conn = open_database(tmp_path / "j.db")
    conn.execute("INSERT INTO reminders(id, text, due_at, status) "
                 "VALUES ('r1', 'call amma', '2026-01-01T09:00:00+05:30', 'pending')")
    conn.commit()
    started = time.monotonic()
    with TestClient(make_app(tmp_path)) as client, client.websocket_connect("/ws") as ws:
        _auth(ws)
        note = collect_until(ws, lambda e: e["type"] == "notification")[-1]["payload"]
        assert (note["title"], note["body"]) == ("Reminder", "call amma")
        assert time.monotonic() - started < 5  # sent on connect, not at the next 15-second check
    assert conn.execute("SELECT status FROM reminders").fetchone()[0] == "fired"


def test_cancel_goes_through_cancelled_to_idle(client: TestClient) -> None:
    with client.websocket_connect("/ws") as ws:
        _auth(ws)
        ws.receive_text()
        _send(ws, "cancel", {})
        states = [json.loads(ws.receive_text())["payload"]["state"] for _ in range(2)]
        assert states == ["cancelled", "idle"]


def test_invalid_event_returns_error(client: TestClient) -> None:
    with client.websocket_connect("/ws") as ws:
        _auth(ws)
        ws.receive_text()
        _send(ws, "nope", {})
        assert json.loads(ws.receive_text())["type"] == "error"


def test_approval_response_for_unknown_request_is_ignored(client: TestClient) -> None:
    with client.websocket_connect("/ws") as ws:
        _auth(ws)
        ws.receive_text()
        _send(ws, "approval_response", {"request_id": "nope", "choice": "approve"})
        _send(ws, "cancel", {})
        states = [json.loads(ws.receive_text())["payload"]["state"] for _ in range(2)]
        assert states == ["cancelled", "idle"]


def test_key_store_failure_is_explained_and_window_stays_connected(
        client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(name: str, value: str) -> None:  # e.g. a work laptop whose policy blocks saved credentials
        raise OSError(1312, "CredWrite", "A specified logon session does not exist.")

    monkeypatch.setattr(secrets, "set_secret", refuse)
    with client.websocket_connect("/ws") as ws:
        _auth(ws)
        ws.receive_text()
        _send(ws, "settings_update", {"gemini_api_key": "AIzaSyFakeKeyForTests1234567890abcdefg"})
        err = json.loads(ws.receive_text())
        assert (err["type"], err["payload"]["code"]) == ("error", "key_not_saved")
        assert "Credential Manager" in err["payload"]["message"] and "AIza" not in json.dumps(err)
        _send(ws, "user_text", {"text": "what time is it?"})
        done = collect_until(ws, lambda e: e["type"] == "assistant_done")
        assert done[-1]["payload"]["stop_reason"] == "quick_command"
    assert not secrets.has_secret(secrets.GEMINI_API_KEY)


def test_undo_event_reverses_the_last_request(tmp_path: Path) -> None:
    with TestClient(make_app(tmp_path)) as client, client.websocket_connect("/ws") as ws:
        _auth(ws)
        ws.receive_text()
        _send(ws, "user_text", {"text": "remind me in 10 minutes to stretch"})
        collect_until_idle(ws)
        _send(ws, "undo", {})
        note = collect_until(ws, lambda e: e["type"] == "notification")[-1]["payload"]
        assert note["title"] == "Undo" and "Reminder cancelled." in note["body"]
        _send(ws, "undo", {})
        again = collect_until(ws, lambda e: e["type"] == "notification")[-1]["payload"]
        assert again["body"] == "There's nothing to undo."
    conn = open_database(tmp_path / "j.db")
    assert conn.execute("SELECT status FROM reminders").fetchone()[0] == "cancelled"


def test_undo_that_quick_command(client: TestClient) -> None:
    with client.websocket_connect("/ws") as ws:
        _auth(ws)
        ws.receive_text()
        _send(ws, "user_text", {"text": "remind me in 10 minutes to stretch"})
        collect_until_idle(ws)
        _send(ws, "user_text", {"text": "undo that"})
        done = [e for e in collect_until_idle(ws) if e["type"] == "assistant_done"][0]
        assert done["payload"]["text"].startswith("Done, I undid that")


def test_activity_query_round_trip(tmp_path: Path) -> None:
    with TestClient(make_app(tmp_path)) as client, client.websocket_connect("/ws") as ws:
        _auth(ws)
        ws.receive_text()
        _send(ws, "user_text", {"text": "remind me in 10 minutes to stretch"})
        collect_until_idle(ws)
        _send(ws, "activity_query", {"limit": 10})
        listing = collect_until(ws, lambda e: e["type"] == "activity_list")[-1]["payload"]
        entry = listing["entries"][0]
        assert (entry["tool"], entry["status"], entry["undoable"]) == ("create_reminder", "ok", True)
        _send(ws, "activity_query", {"tool": "move"})
        assert collect_until(ws, lambda e: e["type"] == "activity_list")[-1]["payload"]["entries"] == []


def test_permission_revoke_round_trip(tmp_path: Path) -> None:
    from jarvis.safety.permissions import PermissionStore

    PermissionStore(open_database(tmp_path / "j.db")).allow("run_command", {"command": "npm test"})
    with TestClient(make_app(tmp_path)) as client, client.websocket_connect("/ws") as ws:
        _auth(ws)
        ws.receive_text()
        _send(ws, "permissions_query", {})
        rules = collect_until(ws, lambda e: e["type"] == "permissions_list")[-1]["payload"]["rules"]
        assert [(r["tool"], r["summary"]) for r in rules] == [("run_command", "npm test")]
        _send(ws, "permission_revoke", {"rule_id": rules[0]["id"]})
        after = collect_until(ws, lambda e: e["type"] == "permissions_list")[-1]["payload"]["rules"]
        assert after == []


def test_undo_event_sends_undo_done(tmp_path: Path) -> None:
    with TestClient(make_app(tmp_path)) as client, client.websocket_connect("/ws") as ws:
        _auth(ws)
        ws.receive_text()
        _send(ws, "user_text", {"text": "remind me in 10 minutes to stretch"})
        collect_until_idle(ws)
        _send(ws, "activity_query", {})
        call_id = collect_until(ws, lambda e: e["type"] == "activity_list")[-1]["payload"]["entries"][0]["id"]
        _send(ws, "undo", {"tool_call_id": call_id})
        done = collect_until(ws, lambda e: e["type"] == "undo_done")[-1]["payload"]
        assert done["tool_call_id"] == call_id and done["failed"] == []
        assert done["undone"] == ["Reminder cancelled."] and "Reminder cancelled." in done["message"]
        _send(ws, "undo", {"tool_call_id": call_id})
        again = collect_until(ws, lambda e: e["type"] == "undo_done")[-1]["payload"]
        assert again["undone"] == [] and again["message"] == "There's nothing to undo."
