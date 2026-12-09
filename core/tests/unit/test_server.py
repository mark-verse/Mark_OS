from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from jarvis import secrets
from jarvis.config import JarvisConfig
from jarvis.server.app import create_app

TOKEN = "test-token-123"


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app(JarvisConfig(), TOKEN))


def _auth(ws, token: str = TOKEN) -> dict:  # type: ignore[no-untyped-def]
    ws.send_text(json.dumps({"type": "auth", "id": "1", "payload": {"token": token}}))
    return json.loads(ws.receive_text())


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
        assert ok["type"] == "auth_ok" and ok["payload"]["has_api_key"] is False
        state = json.loads(ws.receive_text())
        assert state == {**state, "type": "state_changed"} and state["payload"]["state"] == "idle"


def test_settings_update_saves_api_key_to_keychain(client: TestClient) -> None:
    with client.websocket_connect("/ws") as ws:
        _auth(ws)
        ws.receive_text()
        ws.send_text(json.dumps({"type": "settings_update", "id": "2",
                                 "payload": {"anthropic_api_key": "sk-ant-abc12345678"}}))
        note = json.loads(ws.receive_text())
        assert note["type"] == "notification"
        assert "sk-ant" not in json.dumps(note)
    assert secrets.get_secret(secrets.ANTHROPIC_API_KEY) == "sk-ant-abc12345678"


def test_user_text_streams_and_returns_to_idle(client: TestClient) -> None:
    with client.websocket_connect("/ws") as ws:
        _auth(ws)
        ws.receive_text()
        ws.send_text(json.dumps({"type": "user_text", "id": "3", "payload": {"text": "hello"}}))
        types = [json.loads(ws.receive_text())["type"] for _ in range(4)]
        assert types == ["state_changed", "assistant_delta", "assistant_done", "state_changed"]


def test_cancel_goes_through_cancelled_to_idle(client: TestClient) -> None:
    with client.websocket_connect("/ws") as ws:
        _auth(ws)
        ws.receive_text()
        ws.send_text(json.dumps({"type": "cancel", "id": "4", "payload": {}}))
        states = [json.loads(ws.receive_text())["payload"]["state"] for _ in range(2)]
        assert states == ["cancelled", "idle"]


def test_invalid_event_returns_error(client: TestClient) -> None:
    with client.websocket_connect("/ws") as ws:
        _auth(ws)
        ws.receive_text()
        ws.send_text(json.dumps({"type": "nope", "id": "5", "payload": {}}))
        assert json.loads(ws.receive_text())["type"] == "error"


def test_approval_response_for_unknown_request_is_ignored(client: TestClient) -> None:
    with client.websocket_connect("/ws") as ws:
        _auth(ws)
        ws.receive_text()
        ws.send_text(json.dumps({"type": "approval_response", "id": "6",
                                 "payload": {"request_id": "nope", "choice": "approve"}}))
        ws.send_text(json.dumps({"type": "cancel", "id": "7", "payload": {}}))
        states = [json.loads(ws.receive_text())["payload"]["state"] for _ in range(2)]
        assert states == ["cancelled", "idle"]
