"""FastAPI app: /health plus an authenticated WebSocket at /ws (loopback only).

The first WebSocket message must be an `auth` event carrying the per-launch token within
AUTH_TIMEOUT_S, otherwise the socket closes with code 4401.
"""

from __future__ import annotations

import asyncio
import hmac

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, ValidationError

from jarvis import __version__, secrets
from jarvis.config import JarvisConfig
from jarvis.logging_setup import get_logger
from jarvis.orchestrator.session import Session
from jarvis.server import events as ev

AUTH_TIMEOUT_S = 5.0
log = get_logger(__name__)


def create_app(config: JarvisConfig, token: str) -> FastAPI:
    app = FastAPI(title="Jarvis core", version=__version__, docs_url=None, redoc_url=None)

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "version": __version__, "assistant": config.assistant_name}

    @app.websocket("/ws")
    async def websocket_endpoint(websocket: WebSocket) -> None:
        await websocket.accept()

        async def send(event: BaseModel) -> None:
            await websocket.send_text(event.model_dump_json())

        try:
            raw = await asyncio.wait_for(websocket.receive_text(), timeout=AUTH_TIMEOUT_S)
            first = ev.client_event_adapter.validate_json(raw)
            if not isinstance(first, ev.Auth) or not hmac.compare_digest(
                first.payload.token.encode(), token.encode()
            ):
                raise PermissionError
        except (TimeoutError, ValidationError, PermissionError, WebSocketDisconnect):
            log.warning("ws_auth_failed")
            await websocket.close(code=4401)
            return

        await send(ev.AuthOk(payload=ev.AuthOkPayload(
            version=__version__,
            assistant_name=config.assistant_name,
            has_api_key=secrets.has_secret(secrets.ANTHROPIC_API_KEY),
        )))
        session = Session(send)
        await send(ev.StateChanged(payload=ev.StateChangedPayload(state=session.machine.state)))
        try:
            while True:
                raw = await websocket.receive_text()
                try:
                    event = ev.client_event_adapter.validate_json(raw)
                except ValidationError as exc:
                    await send(ev.Error(payload=ev.ErrorPayload(
                        message=f"Invalid event: {exc.errors()[0]['msg']}", code="bad_event")))
                    continue
                await session.handle(event)
        except WebSocketDisconnect:
            log.info("ws_disconnected")

    return app
