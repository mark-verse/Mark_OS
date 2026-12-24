from __future__ import annotations

import asyncio

from pydantic import BaseModel

from jarvis.brain.agent import BUDGET_TOOL
from jarvis.orchestrator.approvals import ApprovalBroker, readback
from jarvis.safety.policy import GateResult
from jarvis.safety.tiers import Decision, RiskTier
from jarvis.server import events as ev
from jarvis.tools.executor import ApprovalRequest


def _request(allow_always: bool = False) -> ApprovalRequest:
    gate = GateResult(Decision.ASK, RiskTier.CONSEQUENTIAL, ["needs approval"], False, allow_always)
    return ApprovalRequest("run_command", {"command": "npm run dev", "api_key": "x"}, gate, "")


async def test_card_sent_and_answer_resolves() -> None:
    sent: list[BaseModel] = []

    async def send(event: BaseModel) -> None:
        sent.append(event)

    broker = ApprovalBroker(send, timeout_s=60)
    task = asyncio.create_task(broker.request(_request()))
    await asyncio.sleep(0)
    card = sent[0]
    assert isinstance(card, ev.ApprovalRequested)
    assert card.payload.readback == "Run the command: npm run dev. Confirm?"
    assert card.payload.args["api_key"] == "[REDACTED]"
    assert broker.resolve(ev.ApprovalResponsePayload(request_id=card.payload.request_id, choice="approve"))
    assert (await task).choice == "approve" and broker.pending_count == 0


async def test_always_allow_downgraded_when_not_offered() -> None:
    sent: list[BaseModel] = []

    async def send(event: BaseModel) -> None:
        sent.append(event)

    broker = ApprovalBroker(send)
    task = asyncio.create_task(broker.request(_request(allow_always=False)))
    await asyncio.sleep(0)
    request_id = sent[0].payload.request_id  # type: ignore[attr-defined]
    broker.resolve(ev.ApprovalResponsePayload(request_id=request_id, choice="always_allow"))
    assert (await task).choice == "approve"


async def test_cancel_all_denies_and_unknown_ids_ignored() -> None:
    async def send(_: BaseModel) -> None:
        return None

    broker = ApprovalBroker(send)
    task = asyncio.create_task(broker.request(_request()))
    await asyncio.sleep(0)
    assert not broker.resolve(ev.ApprovalResponsePayload(request_id="nope", choice="approve"))
    broker.cancel_all()
    assert (await task).choice == "deny"


def test_readback_delete() -> None:
    gate = GateResult(Decision.ASK, RiskTier.CONSEQUENTIAL, [], False, False)
    req = ApprovalRequest("delete", {"paths": ["a", "b"]}, gate, "")
    assert readback(req) == "Move 2 items to the Recycle Bin. Confirm?"


def test_readback_budget() -> None:
    gate = GateResult(Decision.ASK, RiskTier.CONSEQUENTIAL, [], False, False)
    args = {"period": "day", "spent_usd": 1.02, "cap_usd": 1.0}
    req = ApprovalRequest("continue_past_budget", args, gate, "")
    assert readback(req) == "Keep using Gemini past your budget for today? Confirm?"


async def test_broker_sends_preview() -> None:
    sent: list[BaseModel] = []

    async def send(event: BaseModel) -> None:
        sent.append(event)

    gate = GateResult(Decision.ASK, RiskTier.CONSEQUENTIAL, ["edit_file is tier 2 by default"], False, True)
    diff = "--- notes.txt (now)\n+++ notes.txt (after)\n-old line\n+new line password=hunter2"
    broker = ApprovalBroker(send, timeout_s=60)
    request = ApprovalRequest("edit_file", {"path": "C:/n.txt"}, gate, "", diff)
    task = asyncio.create_task(broker.request(request))
    await asyncio.sleep(0)
    card = sent[0]
    assert isinstance(card, ev.ApprovalRequested)
    preview = card.payload.preview or ""
    assert "-old line" in preview and "+new line" in preview and "hunter2" not in preview
    broker.cancel_all()
    assert (await task).choice == "deny"


async def _card(request: ApprovalRequest) -> ev.ApprovalRequested:
    sent: list[BaseModel] = []

    async def send(event: BaseModel) -> None:
        sent.append(event)

    broker = ApprovalBroker(send)
    task = asyncio.create_task(broker.request(request))
    await asyncio.sleep(0)
    broker.cancel_all()
    await task
    card = sent[0]
    assert isinstance(card, ev.ApprovalRequested)
    return card


async def test_card_shows_the_policy_reasons_and_the_model_note() -> None:
    gate = GateResult(Decision.ASK, RiskTier.CONSEQUENTIAL, ["moves items to the Recycle Bin"])
    note = "Clearing old files as you asked."
    card = await _card(ApprovalRequest("delete", {"paths": ["a.txt"]}, gate, note))
    assert card.payload.reason == "moves items to the Recycle Bin"
    assert card.payload.model_note == "Clearing old files as you asked."


async def test_budget_card_has_no_model_note() -> None:
    cap = "You have used $1.00 of your $1.00 daily budget."
    gate = GateResult(Decision.ASK, RiskTier.CONSEQUENTIAL, [cap])
    card = await _card(ApprovalRequest(BUDGET_TOOL, {"period": "day"}, gate, ""))
    assert card.payload.model_note is None and card.payload.reason.startswith("You have used $1.00")
