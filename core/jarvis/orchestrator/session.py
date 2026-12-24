"""Per-connection session: routes client events, owns the state machine, and answers each request.

A request that matches a quick command is answered without AI (free, instant). Anything else goes to
the Gemini agent once a key is saved. Turns run as asyncio tasks so `cancel` and `approval_response`
are handled while a turn runs.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel

from jarvis import secrets
from jarvis.audit.log import AuditLog
from jarvis.audit.undo import UndoJournal
from jarvis.brain.agent import Agent, TurnResult
from jarvis.brain.language import detect_language
from jarvis.brain.quick import is_stop_command, match_quick, run_quick, undo_reply
from jarvis.brain.replies import reply
from jarvis.brain.services import BrainServices
from jarvis.brain.types import ChatModel, Usage
from jarvis.logging_setup import get_logger
from jarvis.orchestrator.approvals import ApprovalBroker
from jarvis.orchestrator.state import AssistantState, StateMachine
from jarvis.safety.path_guard import PathGuard
from jarvis.safety.permissions import PermissionStore
from jarvis.safety.policy import PolicyEngine
from jarvis.safety.redact import redact_text
from jarvis.server import events as ev
from jarvis.tools.executor import ApprovalOutcome, ApprovalRequest, ToolExecutor

Send = Callable[[BaseModel], Awaitable[None]]
log = get_logger(__name__)

_INTERNAL_ERROR = "Something went wrong on my side. Please try again."
_BUSY = "Still working on the last request. Say stop to cancel it."
_EMPTY_KEY = "That API key is empty. Copy the key from Google AI Studio and paste it again."
_KEY_NOT_SAVED = ("Windows Credential Manager would not store the key, so it was not saved. "
                  "On a work laptop a security policy can block this; "
                  "your IT team can say whether it is allowed.")
_KEY_TYPE_NOTES = {
    "free": "Free tier: I'll ask before sending your files, clipboard or command output to Gemini.",
    "paid": "Paid or credits: I'll track the estimated cost against your budget.",
}
_TITLE_LIMIT = 80


class Session:
    def __init__(self, send: Send, services: BrainServices) -> None:
        self._send = send
        self._services = services
        self._pending: list[BaseModel] = []
        self.machine = StateMachine(on_change=self._queue_state)
        safety = services.config.safety
        self.approvals = ApprovalBroker(send, timeout_s=safety.approval_timeout_s)
        self._permissions = PermissionStore(services.conn)
        self._executor = ToolExecutor(
            services.registry,
            PolicyEngine(PathGuard(services.config.resolved_allowed_roots()), safety.allowlisted_commands),
            AuditLog(services.conn), UndoJournal(services.conn), self._approve,
            approval_timeout_s=safety.approval_timeout_s, permissions=self._permissions)
        self._agent: Agent | None = None
        self._model: ChatModel | None = None
        self._retired: list[ChatModel] = []  # replaced model clients, closed once no turn uses them
        self._conversation_id: str | None = None
        self._turn: asyncio.Task[None] | None = None

    # -- lifecycle -----------------------------------------------------------------------------------

    async def start(self) -> None:
        """First messages after sign-in: the current state, then the usage line once a key is saved."""
        await self._send(ev.StateChanged(payload=ev.StateChangedPayload(state=self.machine.state)))
        if secrets.has_secret(secrets.GEMINI_API_KEY):
            await self._send_usage()

    async def notify(self, title: str, body: str) -> None:
        await self._send(ev.Notification(payload=ev.NotificationPayload(title=title, body=body)))

    async def close(self) -> None:
        """The window went away: stop any running turn and release the model client."""
        self.approvals.cancel_all()
        await self._stop_turn()
        await self._drop_agent()

    # -- state ---------------------------------------------------------------------------------------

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

    # -- client events -------------------------------------------------------------------------------

    async def handle(self, event: BaseModel) -> None:
        if isinstance(event, ev.SettingsUpdate):
            await self._handle_settings(event)
        elif isinstance(event, ev.Cancel):
            await self.cancel()
        elif isinstance(event, ev.ApprovalResponse):
            self.approvals.resolve(event.payload)
        elif isinstance(event, ev.UserText):
            if is_stop_command(event.payload.text, self._services.config.assistant_name):
                await self._handle_stop(event)  # typed stop words work like the kill switch
                return
            # Turns run as tasks so cancel and approval answers are received while a turn runs.
            if self._busy():
                await self._send(ev.Error(payload=ev.ErrorPayload(message=_BUSY, code="busy")))
                return
            self._turn = asyncio.create_task(self._handle_user_text(event))
        elif isinstance(event, ev.Undo):
            await self._handle_undo(event.payload)
        elif isinstance(event, ev.ActivityQuery):
            q = event.payload
            since = q.since.isoformat() if q.since else None
            entries = self._executor.audit.query(q.tool, q.tier, since, q.limit)
            await self._send(ev.ActivityList(payload=ev.ActivityListPayload(
                entries=[ev.ActivityEntry.model_validate(entry) for entry in entries])))
        elif isinstance(event, ev.PermissionsQuery):
            await self._send_rules()
        elif isinstance(event, ev.PermissionRevoke):
            self._permissions.revoke(event.payload.rule_id)
            await self._send_rules()
        else:
            await self._send(ev.Error(payload=ev.ErrorPayload(
                message=f"'{getattr(event, 'type', '?')}' is not available yet in this build.",
                code="not_implemented",
            )))

    async def cancel(self) -> None:
        """Kill switch: stop speaking, deny pending approvals, cancel the running turn (and the command it
        runs), return to IDLE. Programs started in their own window on request keep running."""
        self._services.speaker.stop()
        self.approvals.cancel_all()
        await self._stop_turn()
        await self.set_state(AssistantState.CANCELLED)
        await self.set_state(AssistantState.IDLE)
        await self._close_retired()

    async def _handle_stop(self, event: ev.UserText) -> None:
        """A typed stop: cancel what runs; when nothing does, stop speaking or say nothing is running."""
        if self._busy():
            await self.cancel()
            return
        speaker = self._services.speaker
        key = "stopped" if speaker.speaking else "nothing_running"
        speaker.stop()
        text = reply(key, detect_language(event.payload.text))
        await self._send(ev.AssistantDelta(payload=ev.AssistantDeltaPayload(turn_id=event.id, text=text)))
        await self._send(ev.AssistantDone(payload=ev.AssistantDonePayload(turn_id=event.id, text=text,
                                                                          stop_reason="quick_command")))

    async def _handle_undo(self, payload: ev.UndoPayload) -> None:
        """The undo button or event: one action by its id, or else the whole last request."""
        if self._busy():
            await self._send(ev.Error(payload=ev.ErrorPayload(message=_BUSY, code="busy")))
            return
        if payload.tool_call_id:
            report = await self._executor.undo_call(payload.tool_call_id)
        else:
            report = await self._executor.undo_request()
        level: Literal["info", "success", "warning"] = (
            "warning" if report.failed else "info" if report.nothing else "success")
        message = undo_reply(report, "en")
        await self._send(ev.UndoDone(payload=ev.UndoDonePayload(
            tool_call_id=payload.tool_call_id, undone=report.undone, failed=report.failed, message=message)))
        await self._send(ev.Notification(payload=ev.NotificationPayload(
            title="Undo", body=message, level=level)))

    async def _send_rules(self) -> None:
        rules = [ev.PermissionRule.model_validate(rule) for rule in self._permissions.rules()]
        await self._send(ev.PermissionsList(payload=ev.PermissionsListPayload(rules=rules)))

    async def _handle_settings(self, event: ev.SettingsUpdate) -> None:
        payload = event.payload
        changed = False
        if payload.gemini_api_key is not None:
            key = payload.gemini_api_key.strip()
            if not key:
                await self._send(ev.Error(payload=ev.ErrorPayload(message=_EMPTY_KEY, code="bad_key")))
            else:
                try:
                    secrets.set_secret(secrets.GEMINI_API_KEY, key)
                except Exception as exc:  # noqa: BLE001 - Windows can refuse (a policy can block saving)
                    error = redact_text(f"{type(exc).__name__}: {exc}")
                    log.warning("api_key_save_failed", error=error)
                    await self._send(ev.Error(payload=ev.ErrorPayload(message=_KEY_NOT_SAVED,
                                                                      code="key_not_saved")))
                else:
                    log.info("api_key_saved")
                    await self._send(ev.Notification(payload=ev.NotificationPayload(
                        title="API key saved", body="Stored in Windows Credential Manager.",
                        level="success")))
                    changed = True
        if payload.key_type is not None:
            self._services.settings.set_key_type(payload.key_type)
            log.info("key_type_saved", key_type=payload.key_type)
            await self._send(ev.Notification(payload=ev.NotificationPayload(
                title="Key type saved", body=_KEY_TYPE_NOTES[payload.key_type], level="success")))
            changed = True
        if changed:
            await self._drop_agent()  # the new key or key type is used from the next request
            if secrets.has_secret(secrets.GEMINI_API_KEY):
                await self._send_usage()

    async def _handle_user_text(self, event: ev.UserText) -> None:
        text, turn_id = event.payload.text, event.id
        try:
            await self.set_state(AssistantState.THINKING)
            result, used_ai = await self._answer(text, turn_id)
            await self._send(ev.AssistantDelta(payload=ev.AssistantDeltaPayload(turn_id=turn_id,
                                                                                text=result.text)))
            await self._send(ev.AssistantDone(payload=ev.AssistantDonePayload(
                turn_id=turn_id, text=result.text, stop_reason=result.stop_reason)))
            self._store(text, result)
            if used_ai:
                await self._send_usage()
            await self._close_retired()
            await self.set_state(AssistantState.IDLE)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("turn_failed")
            await self._send(ev.Error(payload=ev.ErrorPayload(message=_INTERNAL_ERROR, code="internal")))
            await self.set_state(AssistantState.ERROR)
            await self.set_state(AssistantState.IDLE)

    # -- answering -----------------------------------------------------------------------------------

    async def _answer(self, text: str, turn_id: str = "") -> tuple[TurnResult, bool]:
        """Returns the reply and whether it went to Gemini."""
        services = self._services
        now = services.clock()
        if services.config.brain.quick_commands:
            match = match_quick(text, now)
            if match is not None:
                answer = await run_quick(match, self._executor, text, now)
                return TurnResult(answer, "quick_command", None, Usage(), 0.0), False
        key = secrets.get_secret(secrets.GEMINI_API_KEY)
        if not key:
            return TurnResult(reply("no_key", detect_language(text)), "no_key", None, Usage(), 0.0), False
        agent = self._agent or self._build_agent(key)
        return await agent.run_turn(text, turn_id), True

    def _build_agent(self, key: str) -> Agent:
        services = self._services
        key_type = services.settings.key_type()
        self._model = services.model_factory(key, key_type)
        self._agent = Agent(model=self._model, executor=self._executor, registry=services.registry,
                            meter=services.meter, config=services.config, key_type=key_type, send=self._send,
                            set_state=self.set_state, confirm=self._approve, clock=services.clock)
        return self._agent

    async def _approve(self, request: ApprovalRequest) -> ApprovalOutcome:
        """Ask in the window. Tool cards come while ACTING, the budget card while THINKING."""
        resume = self.machine.state
        await self.set_state(AssistantState.AWAITING_APPROVAL)
        outcome = await self.approvals.request(request)
        await self.set_state(resume)
        return outcome

    async def _send_usage(self) -> None:
        services = self._services
        summary = services.meter.summary(services.settings.key_type(), services.config.models.default)
        await self._send(ev.UsageUpdated(payload=ev.UsageUpdatedPayload(
            key_type=summary.key_type, summary=summary.text, warn=summary.warn,
            requests_today=summary.requests_today, request_limit=summary.request_limit,
            today_usd=round(summary.today_usd, 4), month_usd=round(summary.month_usd, 4),
            daily_cap_usd=summary.daily_cap_usd, monthly_cap_usd=summary.monthly_cap_usd)))

    def _store(self, text: str, result: TurnResult) -> None:
        """Keep the exchange in this session's conversation (secrets masked)."""
        conn = self._services.conn
        now = datetime.now(UTC).isoformat(timespec="seconds")
        user_text = redact_text(text)
        if self._conversation_id is None:
            self._conversation_id = uuid.uuid4().hex
            conn.execute("INSERT INTO conversations(id, started_at, title) VALUES (?, ?, ?)",
                         (self._conversation_id, now, user_text[:_TITLE_LIMIT]))
        conn.execute(
            "INSERT INTO messages(id, conversation_id, role, content_json, created_at) "
            "VALUES (?, ?, 'user', ?, ?)",
            (uuid.uuid4().hex, self._conversation_id, json.dumps({"text": user_text}, ensure_ascii=False),
             now))
        content = {"text": redact_text(result.text), "stop_reason": result.stop_reason}
        conn.execute(
            "INSERT INTO messages(id, conversation_id, role, content_json, model, tokens_in, tokens_out, "
            "cost_usd, created_at) VALUES (?, ?, 'assistant', ?, ?, ?, ?, ?, ?)",
            (uuid.uuid4().hex, self._conversation_id, json.dumps(content, ensure_ascii=False), result.model,
             result.usage.input_tokens, result.usage.output_tokens, result.cost_usd, now))
        conn.commit()

    # -- helpers -------------------------------------------------------------------------------------

    def _busy(self) -> bool:
        return self._turn is not None and not self._turn.done()

    async def _stop_turn(self) -> None:
        if self._turn is None or self._turn.done():
            return
        self._turn.cancel()
        try:
            await self._turn
        except asyncio.CancelledError:
            current = asyncio.current_task()
            if current is not None and current.cancelling():
                raise  # we are being cancelled ourselves
        except Exception:  # noqa: BLE001 - the turn already failed and has nothing left to report
            log.warning("turn_failed_while_stopping")

    async def _drop_agent(self) -> None:
        if self._model is not None:
            self._retired.append(self._model)
        self._agent = self._model = None
        if not self._busy():
            await self._close_retired()

    async def _close_retired(self) -> None:
        while self._retired:
            model = self._retired.pop()
            try:
                await model.aclose()
            except Exception:  # noqa: BLE001 - closing is best effort
                log.warning("model_close_failed")
