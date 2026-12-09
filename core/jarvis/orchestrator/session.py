"""Per-connection session: routes client events, owns the state machine.

Phase 0 handles auth, settings (API key to keychain) and cancel. The brain (Phase 1) plugs in
at `_handle_user_text`.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable

from jarvis import secrets
from jarvis.logging_setup import get_logger
from jarvis.orchestrator.approvals import ApprovalBroker
from jarvis.orchestrator.state import AssistantState, StateMachine
from jarvis.server import events as ev

Send = Callable[[ev.BaseModel], Awaitable[None]]
log = get_logger(__name__)


class Session:
    def __init__(self, send: Send) -> None:
        self._send = send
        self._pending: list[ev.BaseModel] = []
        self.machine = StateMachine(on_change=self._queue_state)
        self.approvals = ApprovalBroker(send)
        self._turn: asyncio.Task[None] | None = None

    def _queue_state(self, previous: AssistantState, current: AssistantState) -> None:
        self._pending.append(
            ev.StateChanged(payload=ev.StateChangedPayload(state=current, previous=previous))
        )

    async def _flush(self) -> None:
        while self._pending:
            await self._send(self._pending.pop(0))

    async def set_state(self, state: AssistantState) -> None:
        self.machine.transition(state)
        await self._flush()

    async def handle(self, event: ev.BaseModel) -> None:
        if isinstance(event, ev.SettingsUpdate):
            await self._handle_settings(event)
        elif isinstance(event, ev.Cancel):
            await self.cancel()
        elif isinstance(event, ev.ApprovalResponse):
            self.approvals.resolve(event.payload)
        elif isinstance(event, ev.UserText):
            # Turns run as tasks so cancel and approval answers are received while a turn runs.
            if self._turn and not self._turn.done():
                await self._send(ev.Error(payload=ev.ErrorPayload(
                    message="Still working on the last request. Say stop to cancel it.", code="busy")))
                return
            self._turn = asyncio.create_task(self._handle_user_text(event))
        else:
            await self._send(ev.Error(payload=ev.ErrorPayload(
                message=f"'{getattr(event, 'type', '?')}' is not available yet in this build.",
                code="not_implemented",
            )))

    async def cancel(self) -> None:
        """Kill switch: deny pending approvals, cancel the running turn, return to IDLE."""
        self.approvals.cancel_all()
        if self._turn and not self._turn.done():
            self._turn.cancel()
            try:
                await self._turn
            except asyncio.CancelledError:
                pass
        await self.set_state(AssistantState.CANCELLED)
        await self.set_state(AssistantState.IDLE)

    async def _handle_settings(self, event: ev.SettingsUpdate) -> None:
        key = event.payload.anthropic_api_key
        if key is not None:
            secrets.set_secret(secrets.ANTHROPIC_API_KEY, key)
            log.info("api_key_saved")
            await self._send(ev.Notification(payload=ev.NotificationPayload(
                title="API key saved", body="Stored in Windows Credential Manager.",
                level="success",
            )))

    async def _handle_user_text(self, event: ev.UserText) -> None:
        turn_id = event.id
        await self.set_state(AssistantState.THINKING)
        text = "I'm connected, but my brain arrives in Phase 1. I heard: " + event.payload.text
        await self._send(ev.AssistantDelta(payload=ev.AssistantDeltaPayload(turn_id=turn_id, text=text)))
        await self._send(ev.AssistantDone(payload=ev.AssistantDonePayload(turn_id=turn_id, text=text)))
        await self.set_state(AssistantState.IDLE)
