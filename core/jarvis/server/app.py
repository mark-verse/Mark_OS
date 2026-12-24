"""FastAPI app: /health plus an authenticated WebSocket at /ws (loopback only).

The first WebSocket message must be an `auth` event carrying the per-launch token within
AUTH_TIMEOUT_S, otherwise the socket closes with code 4401. The app owns the database, the brain's
shared services and the reminder loop for its whole life.
"""

from __future__ import annotations

import asyncio
import contextlib
import hmac
from collections.abc import AsyncIterator
from pathlib import Path

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, ValidationError

from jarvis import __version__, secrets
from jarvis.brain.language import detect_language
from jarvis.brain.replies import reply
from jarvis.brain.services import BrainServices, ModelFactory
from jarvis.config import JarvisConfig, data_dir
from jarvis.logging_setup import get_logger
from jarvis.orchestrator.session import Session
from jarvis.platform import get_platform
from jarvis.scheduler.reminders import ReminderScheduler
from jarvis.server import events as ev
from jarvis.storage.db import open_database

AUTH_TIMEOUT_S = 5.0
log = get_logger(__name__)


def create_app(config: JarvisConfig, token: str, *, db_path: Path | None = None,
               model_factory: ModelFactory | None = None) -> FastAPI:
    conn = open_database(db_path or data_dir() / "jarvis.db")
    services = BrainServices.create(config, conn, model_factory)
    sessions: set[Session] = set()

    async def notify(title: str, body: str) -> int:
        """Send a notice to every open window. Returns how many got it."""
        delivered = 0
        for session in list(sessions):
            try:
                await session.notify(title, body)
                delivered += 1
            except Exception:  # noqa: BLE001 - a window that is closing must not stop the others
                log.warning("notify_failed")
        return delivered

    async def alert(text: str) -> bool:
        """A Windows notification, then the reminder said aloud (as configured). True if either worked."""
        lang = detect_language(text)
        shown = False
        if config.reminders.os_notification:
            title = reply("reminder_title", lang)
            shown = await asyncio.to_thread(get_platform().show_notification, title, text)
        spoken = False
        if config.reminders.speak:
            line = reply("reminder_alert", lang, text=text)
            services.speaker.say(line, reply("reminder_alert_fallback", lang))
            spoken = services.speaker.speaking
        return shown or spoken

    reminders = ReminderScheduler(conn, notify, alert=alert)

    async def deliver_due_reminders() -> None:
        try:
            await reminders.fire_due()
        except Exception:  # noqa: BLE001 - a reminder problem must not break the connection
            log.exception("reminder.check_failed")

    @contextlib.asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        reminder_loop = asyncio.create_task(reminders.run())
        try:
            yield
        finally:
            reminder_loop.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await reminder_loop
            conn.close()

    app = FastAPI(title="Jarvis core", version=__version__, docs_url=None, redoc_url=None, lifespan=lifespan)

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
            has_api_key=secrets.has_secret(secrets.GEMINI_API_KEY),
            key_type=services.settings.key_type(),
        )))
        session = Session(send, services)
        sessions.add(session)
        try:
            await session.start()
            await deliver_due_reminders()  # reminders that came due while no window was open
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
        finally:
            sessions.discard(session)
            await session.close()

    return app
