from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from pydantic import BaseModel

from jarvis.audit.log import AuditLog
from jarvis.audit.undo import UndoJournal
from jarvis.brain.agent import BUDGET_TOOL, Agent
from jarvis.brain.replies import reply
from jarvis.brain.types import (
    AuthError,
    BlockedError,
    ModelReply,
    RateLimitedError,
    ToolCall,
    TransientError,
    Usage,
)
from jarvis.brain.usage import UsageMeter
from jarvis.config import BrainConfig, JarvisConfig, SafetyConfig
from jarvis.orchestrator.state import AssistantState
from jarvis.safety.path_guard import PathGuard
from jarvis.safety.policy import PolicyEngine
from jarvis.storage.db import open_database
from jarvis.storage.settings import AppSettings
from jarvis.tools.catalog import build_registry
from jarvis.tools.executor import ApprovalOutcome, ApprovalRequest, ToolExecutor
from tests.fakes import FakeChatModel, text_reply, tool_reply

IST = ZoneInfo("Asia/Kolkata")
FL = "gemini-3.5-flash-lite"


@dataclass
class Harness:
    agent: Agent
    model: FakeChatModel
    meter: UsageMeter
    events: list[Any] = field(default_factory=list)
    states: list[AssistantState] = field(default_factory=list)
    approvals: list[ApprovalRequest] = field(default_factory=list)
    sleeps: list[float] = field(default_factory=list)

    def notifications(self) -> list[str]:
        return [e.payload.body for e in self.events if e.type == "notification"]


HarnessFactory = Callable[..., Harness]


@pytest.fixture
def harness(tmp_path: Path) -> HarnessFactory:
    def build(key_type: str, replies: list[ModelReply | Exception], approve: bool | None = True,
              max_tool_calls: int = 20, history_turns: int = 6, max_request_seconds: int = 300) -> Harness:
        conn = open_database(tmp_path / f"jarvis-{len(list(tmp_path.glob('*.db')))}.db")
        config = JarvisConfig(
            safety=SafetyConfig(allowed_roots=[str(tmp_path)], max_tool_calls_per_request=max_tool_calls,
                                max_request_seconds=max_request_seconds),
            brain=BrainConfig(history_turns=history_turns))
        registry = build_registry(config, conn)
        fixed = datetime(2026, 12, 23, 5, 0, tzinfo=UTC)
        meter = UsageMeter(conn, config, AppSettings(conn), clock=lambda: fixed, local_tz=IST)
        model = FakeChatModel(replies)
        approvals: list[ApprovalRequest] = []
        events: list[Any] = []
        states: list[AssistantState] = []
        sleeps: list[float] = []

        async def approver(request: ApprovalRequest) -> ApprovalOutcome:
            approvals.append(request)
            if approve is None:
                raise TimeoutError  # the owner never answers the card
            return ApprovalOutcome("approve" if approve else "deny")

        async def send(event: BaseModel) -> None:
            events.append(event)

        async def set_state(state: AssistantState) -> None:
            states.append(state)

        async def sleep(seconds: float) -> None:
            sleeps.append(seconds)

        executor = ToolExecutor(registry, PolicyEngine(PathGuard(config.resolved_allowed_roots())),
                                AuditLog(conn), UndoJournal(conn), approver)
        agent = Agent(model=model, executor=executor, registry=registry, meter=meter, config=config,
                      key_type=key_type, send=send, set_state=set_state, confirm=approver, sleep=sleep)  # type: ignore[arg-type]
        return Harness(agent, model, meter, events, states, approvals, sleeps)

    return build


async def test_plain_answer(harness: HarnessFactory) -> None:
    h = harness("free", [text_reply("Hi!")])
    r = await h.agent.run_turn("hello")
    assert (r.text, r.stop_reason, r.model, h.agent.history_length) == ("Hi!", "end_turn", FL, 1)
    assert h.meter.requests_today(FL) == 1 and r.usage == Usage(100, 0, 10) and r.cost_usd == 0.0
    assert h.model.calls[0]["system"] and h.model.calls[0]["tools"]
    assert h.model.calls[0]["thinking"] == "low" and h.states == [AssistantState.THINKING]
    assert h.model.calls[0]["history"][0]["text"].startswith("[Local time: ")


async def test_tool_call_then_answer(harness: HarnessFactory, tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("x")
    listing = ToolCall("c1", "list_dir", {"path": str(tmp_path)})
    h = harness("free", [tool_reply(listing), text_reply("1 file.")])
    r = await h.agent.run_turn("what's in my folder")
    assert r.text == "1 file."
    assert [(e.type, e.payload.tool_call_id) for e in h.events if e.type.startswith("tool_")] == \
        [("tool_started", "c1"), ("tool_finished", "c1")]
    last = h.model.calls[1]["history"][-1]
    assert last["role"] == "tool" and last["results"][0][1].startswith("[ok]")
    assert h.states == [AssistantState.THINKING, AssistantState.ACTING, AssistantState.THINKING]
    assert r.usage == Usage(200, 0, 20)


async def test_results_sent_together_in_call_order(harness: HarnessFactory) -> None:
    h = harness("free", [tool_reply(ToolCall("a", "get_datetime", {}), ToolCall("b", "system_info", {})),
                         text_reply("done")])
    await h.agent.run_turn("time and battery")
    second = h.model.calls[1]["history"]
    assert second[-2] == {"role": "model", "calls": [("a", "get_datetime"), ("b", "system_info")]}
    assert [x[0] for x in second[-1]["results"]] == ["a", "b"]


async def test_finished_turn_keeps_native_messages(harness: HarnessFactory) -> None:
    h = harness("free", [tool_reply(ToolCall("a", "get_datetime", {})), text_reply("It's noon."),
                         text_reply("ok")])
    await h.agent.run_turn("time?")
    await h.agent.run_turn("thanks")
    history = h.model.calls[-1]["history"]
    assert [m["role"] for m in history] == ["user", "model", "tool", "model", "user"]


async def test_local_tool_ids_are_unique_in_ui_events(harness: HarnessFactory) -> None:
    h = harness("free", [tool_reply(ToolCall("local-0", "get_datetime", {})),
                         tool_reply(ToolCall("local-0", "get_datetime", {})), text_reply("done")])
    await h.agent.run_turn("twice")
    started = [e.payload.tool_call_id for e in h.events if e.type == "tool_started"]
    finished = [e.payload.tool_call_id for e in h.events if e.type == "tool_finished"]
    assert len(set(started)) == 2 and started == finished


async def test_free_key_privacy_card_then_deny(harness: HarnessFactory, tmp_path: Path) -> None:
    f = tmp_path / "secret.txt"
    f.write_text("office plan")
    h = harness("free", [tool_reply(ToolCall("c1", "read_file", {"path": str(f)})), text_reply("Okay.")],
                approve=False)
    await h.agent.run_turn("read secret.txt")
    assert h.approvals and "free Gemini tier" in " ".join(h.approvals[0].gate.reasons)
    assert h.model.calls[1]["history"][-1]["results"][0][1].startswith("[denied]")
    finished = [e.payload for e in h.events if e.type == "tool_finished"]
    assert finished[0].status == "denied" and not finished[0].undoable


async def test_paid_key_reads_without_card(harness: HarnessFactory, tmp_path: Path) -> None:
    f = tmp_path / "notes.txt"
    f.write_text("hello")
    h = harness("paid", [tool_reply(ToolCall("c1", "read_file", {"path": str(f)})), text_reply("Done.")])
    r = await h.agent.run_turn("read notes.txt")
    assert h.approvals == [] and r.cost_usd > 0


async def test_unknown_tool_and_bad_args_go_back_to_model(harness: HarnessFactory) -> None:
    h = harness("free", [tool_reply(ToolCall("c1", "no_such_tool", {}),
                                    ToolCall("c2", "list_dir", {"wrong": 1})),
                         text_reply("Sorry.")])
    r = await h.agent.run_turn("do it")
    assert r.stop_reason == "end_turn"
    assert [x[2] for x in h.model.calls[1]["history"][-1]["results"]] == [True, True]
    started = [e.payload for e in h.events if e.type == "tool_started"]
    assert started[0].risk_tier == 0


async def test_empty_model_reply_gets_fallback_text(harness: HarnessFactory) -> None:
    r = await harness("free", [text_reply("")]).agent.run_turn("hello")
    assert (r.text, r.stop_reason) == (reply("empty", "en"), "end_turn")
    r = await harness("free", [text_reply("   ")]).agent.run_turn("nalla yosichu sollu")
    assert r.text == reply("empty", "tanglish")


async def test_cut_off_answer_keeps_text_with_a_note(harness: HarnessFactory) -> None:
    r = await harness("free", [text_reply("Part one", finish_reason="max_tokens")]).agent.run_turn("long")
    assert r.text == "Part one\n" + reply("cut_off", "en")


async def test_user_secret_is_redacted_before_model(harness: HarnessFactory) -> None:
    h = harness("free", [text_reply("ok")])
    await h.agent.run_turn("my key is sk-abcdefghijklmnopqrstuvwxyz123456 save it")
    sent = h.model.calls[0]["history"][-1]["text"]
    assert "[REDACTED]" in sent and "sk-abcdef" not in sent


async def test_tool_args_are_redacted_in_ui_events(harness: HarnessFactory) -> None:
    h = harness("free", [tool_reply(ToolCall("c1", "create_reminder",
                                             {"text": "use AIzaSyA1234567890abcdefghijklmnopqrstuv",
                                              "due_at": "2099-01-01T09:00:00+05:30"})), text_reply("ok")])
    await h.agent.run_turn("remind me")
    started = [e.payload for e in h.events if e.type == "tool_started"][0]
    assert "AIza" not in str(started.args) and started.risk_tier == 1


async def test_cancel_mid_request_commits_nothing(harness: HarnessFactory) -> None:
    h = harness("free", [text_reply("later")])
    h.model.block = asyncio.Event()
    task = asyncio.create_task(h.agent.run_turn("slow question"))
    while not h.model.calls:
        await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert h.agent.history_length == 0
    h.model.block = None
    assert (await h.agent.run_turn("again")).text == "later"
    assert h.agent.history_length == 1


async def test_max_tool_calls_stops_and_keeps_history_clean(harness: HarnessFactory) -> None:
    h = harness("free", [tool_reply(ToolCall(f"c{i}", "get_datetime", {})) for i in range(3)]
                + [text_reply("x")], max_tool_calls=2)
    r = await h.agent.run_turn("loop")
    assert (r.stop_reason, r.text) == ("max_tool_calls", reply("too_many_steps", "en"))
    assert h.agent.history_length == 1
    assert len([e for e in h.events if e.type == "tool_started"]) == 2
    await h.agent.run_turn("next")
    assert [m["role"] for m in h.model.calls[-1]["history"]] == ["user", "model", "user"]


async def test_request_time_limit(harness: HarnessFactory) -> None:
    h = harness("free", [tool_reply(ToolCall("c1", "get_datetime", {})), text_reply("x")],
                max_request_seconds=0)
    r = await h.agent.run_turn("slow")
    assert (r.stop_reason, r.text) == ("timeout", reply("timeout", "en")) and len(h.model.calls) == 1


async def test_daily_limit_marks_model(harness: HarnessFactory) -> None:
    h = harness("free", [RateLimitedError("quota", daily=True)])
    r = await h.agent.run_turn("hi")
    assert r.stop_reason == "daily_limit" and h.meter.is_exhausted(FL)
    assert r.text == reply("daily_limit", "en", reset="1:30 PM")


async def test_per_minute_429_waits_and_retries_once(harness: HarnessFactory) -> None:
    h = harness("free", [RateLimitedError("slow", retry_after_s=7), text_reply("done")])
    assert (await h.agent.run_turn("hi")).text == "done" and h.sleeps == [7.0]


async def test_second_per_minute_429_stops(harness: HarnessFactory) -> None:
    h = harness("free", [RateLimitedError("slow"), RateLimitedError("slow", retry_after_s=300)])
    r = await h.agent.run_turn("hi")
    assert (r.stop_reason, r.text) == ("rate_limited", reply("rate_busy", "en")) and h.sleeps == [10.0]


async def test_free_key_waits_for_a_per_minute_slot(harness: HarnessFactory) -> None:
    h = harness("free", [text_reply("ok")])
    for _ in range(10):  # the free per-minute limit of the default model, all "now"
        h.meter.record(FL, "free", Usage(1, 0, 1))
    await h.agent.run_turn("hi")
    assert h.sleeps == [60.0]


async def test_auth_and_network_errors_reply_in_users_language(harness: HarnessFactory) -> None:
    assert (await harness("free", [AuthError("bad")]).agent.run_turn("hi")).text == reply("bad_key", "en")
    r = await harness("free", [TransientError("x")]).agent.run_turn("மணி என்ன ஆச்சு?")
    assert (r.stop_reason, r.text) == ("unreachable", reply("unreachable", "ta"))
    r = await harness("free", [BlockedError("x")]).agent.run_turn("hi")
    assert (r.stop_reason, r.text) == ("blocked", reply("blocked", "en"))


async def test_malformed_call_after_retry_is_a_model_error(harness: HarnessFactory) -> None:
    r = await harness("free", [text_reply("", finish_reason="malformed_function_call")]).agent.run_turn("hi")
    assert (r.stop_reason, r.text) == ("model_error", reply("model_error", "en"))


async def test_budget_over_asks_and_stops_on_deny(harness: HarnessFactory) -> None:
    h = harness("paid", [text_reply("never")], approve=False)
    h.meter.record("gemini-helium", "paid", Usage(0, 0, 1_500_000))  # $11.25 > $10
    r = await h.agent.run_turn("hi")
    assert r.stop_reason == "budget" and h.model.calls == [] and r.text == reply("budget_declined", "en")
    card = h.approvals[0]
    assert card.tool == "continue_past_budget" and card.args["period"] == "month"
    assert "$11.25" in card.gate.reasons[0] and "$10.00" in card.gate.reasons[0] and card.reason == ""
    # "No" holds for the rest of the period: no second card, no model call.
    assert (await h.agent.run_turn("please")).stop_reason == "budget" and len(h.approvals) == 1


async def test_budget_over_approved_continues_and_is_remembered(harness: HarnessFactory) -> None:
    h = harness("paid", [text_reply("one"), text_reply("two")])
    h.meter.record("gemini-helium", "paid", Usage(0, 0, 1_500_000))
    await h.agent.run_turn("hi")
    await h.agent.run_turn("again")
    assert len(h.approvals) == 1 and h.meter.overage_approved("month") and h.meter.overage_approved("day")


async def test_budget_warning_is_sent_once_per_period(harness: HarnessFactory) -> None:
    h = harness("paid", [text_reply("one"), text_reply("two")])
    h.meter.record("gemini-helium", "paid", Usage(0, 0, 113_334))  # about $0.85 of the $1.00 day
    await h.agent.run_turn("hi")
    await h.agent.run_turn("again")
    warnings = [n for n in h.notifications() if "daily" in n]
    assert len(warnings) == 1 and "$0.85" in warnings[0] and "$1.00" in warnings[0]


async def test_unavailable_when_everything_exhausted(harness: HarnessFactory) -> None:
    h = harness("free", [text_reply("never")])
    h.meter.mark_exhausted(FL)
    h.meter.mark_exhausted("gemini-3.1-flash-lite")
    r = await h.agent.run_turn("hi")
    assert r.stop_reason == "unavailable" and h.model.calls == [] and r.model is None


async def test_history_is_trimmed(harness: HarnessFactory) -> None:
    h = harness("free", [text_reply(str(i)) for i in range(4)], history_turns=2)
    for t in ("a", "b", "c"):
        await h.agent.run_turn(t)
    assert h.agent.history_length == 2
    await h.agent.run_turn("d")
    assert h.model.calls[-1]["history"][0]["text"].endswith("\nb")


async def test_no_history_when_turned_off(harness: HarnessFactory) -> None:
    h = harness("free", [text_reply("1"), text_reply("2")], history_turns=0)
    await h.agent.run_turn("a")
    await h.agent.run_turn("b")
    assert h.agent.history_length == 0 and len(h.model.calls[-1]["history"]) == 1


async def test_deep_fallback_sends_notification(harness: HarnessFactory) -> None:
    h = harness("free", [text_reply("ok")])
    for _ in range(18):
        h.meter.record("gemini-helium", "free", Usage(1, 0, 1))
    await h.agent.run_turn("think carefully about this")
    assert any("Helium" in body for body in h.notifications())
    assert h.model.calls[0]["model"] == FL


async def test_deep_request_uses_deep_model_and_thinking(harness: HarnessFactory) -> None:
    h = harness("free", [text_reply("ok")])
    r = await h.agent.run_turn("think carefully about my folders")
    assert (r.model, h.model.calls[0]["thinking"]) == ("gemini-helium", "medium")


async def test_empty_answer_is_not_kept_as_a_model_message(harness: HarnessFactory) -> None:
    empty = ModelReply(text="", tool_calls=[], usage=Usage(100, 0, 0), message=None, finish_reason="stop")
    h = harness("free", [empty, text_reply("ok")])
    assert (await h.agent.run_turn("hello")).text == reply("empty", "en")
    await h.agent.run_turn("again")
    history = h.model.calls[-1]["history"]
    assert None not in history and history[1] == {"role": "model", "text": reply("empty", "en")}


async def test_unanswered_budget_card_asks_again_next_time(harness: HarnessFactory) -> None:
    h = harness("paid", [text_reply("later")], approve=None)
    h.meter.record("gemini-helium", "paid", Usage(0, 0, 1_500_000))
    r = await h.agent.run_turn("hi")
    assert r.stop_reason == "budget" and h.model.calls == [] and not h.meter.overage_declined("month")
    await h.agent.run_turn("hi again")
    assert len(h.approvals) == 2  # asked again, not switched off for the rest of the month


# -- the model's note on cards, audit ids, the plan checklist ---------------------------------------------

FAKE_KEY = "AIzaSy" + "x" * 33


def _noted(text: str, *calls: ToolCall) -> ModelReply:
    return ModelReply(text=text, tool_calls=list(calls), usage=Usage(100, 0, 10),
                      message={"role": "model", "calls": [(c.id, c.name) for c in calls]},
                      finish_reason="tool_calls")


async def test_model_note_reaches_the_card(harness: HarnessFactory, tmp_path: Path) -> None:
    doomed = tmp_path / "old.txt"
    doomed.write_text("x")
    call = ToolCall("c1", "delete", {"paths": [str(doomed)]})
    note = f"Clearing old.txt as you asked. {FAKE_KEY} " + "more words " * 60
    h = harness("free", [_noted(note, call), text_reply("Done.")])
    await h.agent.run_turn("clear my old files")
    reason = h.approvals[0].reason
    assert reason.startswith("Clearing old.txt as you asked.")
    assert FAKE_KEY not in reason and len(reason) <= 300  # redacted and capped


async def test_budget_card_has_no_model_note(harness: HarnessFactory) -> None:
    h = harness("paid", [text_reply("Hi!")])
    h.meter.record(FL, "paid", Usage(input_tokens=50_000_000, output_tokens=5_000_000))
    await h.agent.run_turn("hello")
    assert h.approvals[0].tool == BUDGET_TOOL and h.approvals[0].reason == ""
    assert h.approvals[0].gate.reasons  # the card still says why: the policy reason names the cap


async def test_tool_finished_carries_the_audit_id(harness: HarnessFactory, tmp_path: Path) -> None:
    listing = ToolCall("c1", "list_dir", {"path": str(tmp_path)})
    h = harness("free", [tool_reply(listing), text_reply("Nothing much.")])
    await h.agent.run_turn("what's in my folder")
    finished = [e for e in h.events if e.type == "tool_finished"]
    rows = h.meter._conn.execute("SELECT id FROM tool_calls WHERE tool = 'list_dir'").fetchall()
    assert [e.payload.audit_id for e in finished] == [rows[0][0]]


async def test_update_plan_sends_plan_updated(harness: HarnessFactory) -> None:
    steps = [{"text": "Find the report", "status": "done"}, {"text": "Summarize it", "status": "active"},
             {"text": "Email the summary", "status": "pending"}]
    h = harness("free", [tool_reply(ToolCall("c1", "update_plan", {"steps": steps})), text_reply("On it.")])
    await h.agent.run_turn("summarize the report and email it", turn_id="t1")
    plans = [e for e in h.events if e.type == "plan_updated"]
    assert [(p.payload.turn_id, [s.model_dump() for s in p.payload.steps]) for p in plans] == [("t1", steps)]
    assert not [e for e in h.events if e.type == "tool_started"]  # the checklist replaces a tool card
