"""The agent loop: route, check limits, call the model, run its tool calls through the safety-gated
executor, and repeat until the model answers in text (spec 7.6).

The model is fixed for a whole turn (Gemini checks the current turn's thought signatures). A finished turn
is kept in history exactly as the model produced it; any other ending keeps only the user's text and the
reply, so an unanswered function call never stays in history. A cancelled turn keeps nothing.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal, cast

from pydantic import BaseModel

from jarvis.brain.language import Lang, detect_language
from jarvis.brain.prompt import build_system_prompt, stamp_user_text
from jarvis.brain.replies import format_time, reply
from jarvis.brain.router import Route, choose_route
from jarvis.brain.types import (
    LOCAL_ID_PREFIX,
    AuthError,
    BlockedError,
    BrainError,
    ChatModel,
    ModelReply,
    RateLimitedError,
    ToolCall,
    ToolResultItem,
    TransientError,
    Usage,
)
from jarvis.brain.usage import Period, UsageMeter
from jarvis.config import JarvisConfig
from jarvis.logging_setup import get_logger
from jarvis.orchestrator.state import AssistantState
from jarvis.safety.policy import GateResult, RequestContext
from jarvis.safety.redact import redact, redact_text
from jarvis.safety.tiers import Decision, RiskTier
from jarvis.server.events import (
    Notification,
    NotificationPayload,
    PlanStep,
    PlanUpdated,
    PlanUpdatedPayload,
    ToolFinished,
    ToolFinishedPayload,
    ToolStarted,
    ToolStartedPayload,
    new_id,
)
from jarvis.storage.settings import KeyType
from jarvis.tools.executor import ApprovalRequest, Approver, ToolExecutor
from jarvis.tools.registry import ToolRegistry

log = get_logger(__name__)

Send = Callable[[BaseModel], Awaitable[None]]
SetState = Callable[[AssistantState], Awaitable[None]]
BUDGET_TOOL = "continue_past_budget"  # the approval card shown when a spending cap is reached
PLAN_TOOL = "update_plan"  # shown as the plan checklist instead of a tool card
_NOTE_LIMIT = 300  # characters of the model's own words shown on a card
_DEFAULT_RETRY_S = 10.0
_MAX_RETRY_S = 60.0
_SUMMARY_LIMIT = 500


def local_now() -> datetime:
    return datetime.now().astimezone()


@dataclass(frozen=True)
class TurnResult:
    text: str
    stop_reason: str
    model: str | None
    usage: Usage
    cost_usd: float


class _Stop(Exception):
    """Ends a turn early with a reply for the owner."""

    def __init__(self, reason: str, text: str) -> None:
        super().__init__(reason)
        self.reason = reason
        self.text = text


class Agent:
    def __init__(self, *, model: ChatModel, executor: ToolExecutor, registry: ToolRegistry, meter: UsageMeter,
                 config: JarvisConfig, key_type: KeyType, send: Send, set_state: SetState, confirm: Approver,
                 clock: Callable[[], datetime] = local_now,
                 sleep: Callable[[float], Awaitable[None]] = asyncio.sleep) -> None:
        self._model = model
        self._executor = executor
        self._registry = registry
        self._meter = meter
        self._config = config
        self._key_type = key_type
        self._send = send
        self._set_state = set_state
        self._confirm = confirm
        self._clock = clock
        self._sleep = sleep
        self._system = build_system_prompt(config.assistant_name)
        self._tools = registry.definitions()
        self._history: list[list[Any]] = []  # one list of the model's own messages per kept turn
        self._turn_id = ""

    @property
    def history_length(self) -> int:
        return len(self._history)

    async def run_turn(self, text: str, turn_id: str = "") -> TurnResult:
        self._turn_id = turn_id  # plan checklists name the turn they belong to
        lang = detect_language(text)
        stamped = stamp_user_text(redact_text(text), self._clock())
        route = choose_route(text, self._config.models, self._meter, self._key_type, lang=lang)
        if route is None:
            message = reply("daily_limit", lang, reset=format_time(self._meter.next_reset()))
            self._keep_plain(stamped, message)
            return TurnResult(message, "unavailable", None, Usage(), 0.0)
        if route.notice:
            await self._notify("Gemini", route.notice, "info")

        ctx = RequestContext(user_text=text, ai_sharing=self._key_type)
        turn: list[Any] = [self._model.user_message(stamped)]
        usage, cost = Usage(), 0.0
        deadline = time.monotonic() + self._config.safety.max_request_seconds
        calls_used = 0
        try:
            while True:
                if len(turn) > 1 and time.monotonic() >= deadline:
                    raise _Stop("timeout", reply("timeout", lang))
                await self._set_state(AssistantState.THINKING)
                await self._check_budget(lang)
                await self._wait_for_slot(route.model)
                answer = await self._call_model(route, turn, lang)
                usage = usage + answer.usage
                cost += self._meter.record(route.model, self._key_type, answer.usage)
                turn.append(answer.message)

                if not answer.tool_calls:
                    final = self._final_text(answer, lang)
                    if not answer.text.strip():  # nothing usable came back: remember the line the owner saw
                        turn[-1] = self._model.assistant_message(final)
                    self._keep(turn)
                    log.info("brain.turn", stop="end_turn", model=route.model, steps=calls_used,
                             tokens_in=usage.input_tokens, tokens_out=usage.output_tokens, cost_usd=cost)
                    return TurnResult(final, "end_turn", route.model, usage, cost)

                calls_used += len(answer.tool_calls)
                if calls_used > self._config.safety.max_tool_calls_per_request:
                    raise _Stop("max_tool_calls", reply("too_many_steps", lang))
                await self._set_state(AssistantState.ACTING)
                note = redact_text(answer.text.strip())[:_NOTE_LIMIT]  # what the model said it is doing
                results = [await self._run_tool(call, ctx, note) for call in answer.tool_calls]
                turn.append(self._model.tool_results_message(results))
        except _Stop as stop:
            self._keep_plain(stamped, stop.text)
            log.info("brain.turn", stop=stop.reason, model=route.model, tokens_in=usage.input_tokens,
                     tokens_out=usage.output_tokens, cost_usd=cost)
            return TurnResult(stop.text, stop.reason, route.model, usage, cost)

    # -- one step ------------------------------------------------------------------------------------

    def _final_text(self, answer: ModelReply, lang: Lang) -> str:
        if answer.finish_reason == "malformed_function_call":  # the adapter already retried once
            raise _Stop("model_error", reply("model_error", lang))
        text = answer.text.strip()
        if answer.finish_reason == "max_tokens":
            return f"{text}\n{reply('cut_off', lang)}" if text else reply("cut_off", lang)
        return text or reply("empty", lang)

    async def _call_model(self, route: Route, turn: list[Any], lang: Lang) -> ModelReply:
        history = [message for kept in self._history for message in kept] + turn
        retried = False
        while True:
            try:
                return await self._model.complete(
                    model=route.model, system=self._system, history=history, tools=self._tools,
                    thinking=route.thinking, max_output_tokens=self._config.brain.max_output_tokens)
            except RateLimitedError as err:
                if err.daily:
                    self._meter.mark_exhausted(route.model)
                    reset = format_time(self._meter.next_reset())
                    raise _Stop("daily_limit", reply("daily_limit", lang, reset=reset)) from err
                if retried:
                    raise _Stop("rate_limited", reply("rate_busy", lang)) from err
                retried = True
                await self._sleep(min(err.retry_after_s or _DEFAULT_RETRY_S, _MAX_RETRY_S))
            except AuthError as err:
                raise _Stop("auth", reply("bad_key", lang)) from err
            except TransientError as err:
                raise _Stop("unreachable", reply("unreachable", lang)) from err
            except BlockedError as err:
                raise _Stop("blocked", reply("blocked", lang)) from err
            except BrainError as err:
                log.warning("brain.model_error", model=route.model, error=str(err))
                raise _Stop("model_error", reply("model_error", lang)) from err

    async def _run_tool(self, call: ToolCall, ctx: RequestContext, note: str = "") -> ToolResultItem:
        if call.name == PLAN_TOOL:
            return await self._run_plan(call, ctx)
        spec = self._registry.get(call.name)
        # Gemini may leave ids out; ours ("local-0") repeat between steps, so the UI gets a fresh one.
        ui_id = new_id() if call.id.startswith(LOCAL_ID_PREFIX) else call.id
        await self._send(ToolStarted(payload=ToolStartedPayload(
            tool_call_id=ui_id, tool=call.name, args=cast(dict[str, Any], redact(call.args)),
            risk_tier=int(spec.risk_tier) if spec else 0)))
        result = await self._executor.execute(call.name, call.args, ctx, reason=note)
        await self._send(ToolFinished(payload=ToolFinishedPayload(
            tool_call_id=ui_id, status=result.status, summary=redact_text(result.summary)[:_SUMMARY_LIMIT],
            undoable=bool(spec is not None and spec.reversible and result.status == "ok"),
            audit_id=result.tool_call_id)))
        return ToolResultItem(call, redact_text(result.as_tool_result_text()), is_error=result.status != "ok")

    async def _run_plan(self, call: ToolCall, ctx: RequestContext) -> ToolResultItem:
        """The plan checklist: shown in the window as a checklist, not as a tool card."""
        result = await self._executor.execute(call.name, call.args, ctx)
        if result.status == "ok" and isinstance(result.data, dict):
            steps = [PlanStep.model_validate(step) for step in result.data.get("steps", [])]
            await self._send(PlanUpdated(payload=PlanUpdatedPayload(turn_id=self._turn_id, steps=steps)))
        return ToolResultItem(call, redact_text(result.as_tool_result_text()), is_error=result.status != "ok")

    # -- limits --------------------------------------------------------------------------------------

    async def _wait_for_slot(self, model: str) -> None:
        if self._key_type != "free":
            return
        wait = self._meter.seconds_until_slot(model)
        if wait > 0:
            await self._sleep(wait)

    def _spent_and_cap(self, period: Period) -> tuple[float, float]:
        budget = self._config.budget
        if period == "month":
            return self._meter.spend_month(), budget.monthly_usd
        return self._meter.spend_today(), budget.daily_usd

    async def _check_budget(self, lang: Lang) -> None:
        """Paid keys only: warn once at 80% of a cap; at 100% ask before going on (spec 7.5)."""
        if self._key_type != "paid":
            return
        over = self._meter.periods_over()
        for period in ("month", "day"):
            spent, cap = self._spent_and_cap(period)
            in_warning = self._config.budget.warn_ratio * cap <= spent and period not in over
            if in_warning and not self._meter.overage_approved(period) and self._meter.should_warn(period):
                body = reply(f"budget_warn_{period}", lang, spent=f"${spent:.2f}", cap=f"${cap:.2f}")
                await self._notify("Gemini budget", body, "warning")
        if not over:
            return
        if any(self._meter.overage_declined(period) for period in over):
            raise _Stop("budget", reply("budget_declined", lang))  # "no" holds until the period resets
        period = over[0]
        spent, cap = self._spent_and_cap(period)
        reason = reply(f"budget_over_{period}", lang, spent=f"${spent:.2f}", cap=f"${cap:.2f}")
        request = ApprovalRequest(  # no model note: this card is JARVIS's own question
            tool=BUDGET_TOOL, args={"period": period, "spent_usd": round(spent, 2), "cap_usd": cap},
            gate=GateResult(Decision.ASK, RiskTier.CONSEQUENTIAL, [reason]), reason="")
        try:
            outcome = await asyncio.wait_for(self._confirm(request),
                                             timeout=self._config.safety.approval_timeout_s)
        except TimeoutError:  # no answer: stop this request, but ask again next time
            raise _Stop("budget", reply("budget_no_answer", lang)) from None
        if outcome.choice in ("approve", "always_allow"):
            for each in over:  # one card covers every cap that is reached
                self._meter.approve_overage(each)
            return
        for each in over:
            self._meter.decline_overage(each)
        raise _Stop("budget", reply("budget_declined", lang))

    # -- history and notices -------------------------------------------------------------------------

    def _keep(self, messages: list[Any]) -> None:
        keep = self._config.brain.history_turns
        self._history.append(messages)
        if keep <= 0:
            self._history.clear()
        elif len(self._history) > keep:
            del self._history[:-keep]

    def _keep_plain(self, stamped: str, text: str) -> None:
        self._keep([self._model.user_message(stamped), self._model.assistant_message(text)])

    async def _notify(self, title: str, body: str, level: Literal["info", "warning"]) -> None:
        await self._send(Notification(payload=NotificationPayload(title=title, body=body, level=level)))
