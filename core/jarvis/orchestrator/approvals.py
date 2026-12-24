"""Approval broker: turns a gate ASK into an `approval_requested` card and waits for the answer.

The executor applies the timeout (no answer within 60 s counts as Deny). Cancel or the kill switch
resolves every pending approval as Deny.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from jarvis.brain.agent import BUDGET_TOOL
from jarvis.safety.redact import redact, redact_text
from jarvis.server import events as ev
from jarvis.tools.executor import ApprovalOutcome, ApprovalRequest

MODEL_NOTE_LIMIT = 300


def readback(request: ApprovalRequest) -> str:
    """One-line spoken confirmation, e.g. 'Run the command: npm run dev. Confirm?'."""
    args = request.args
    if request.tool == "run_command":
        return f"Run the command: {args.get('command', '')}. Confirm?"
    if request.tool == "delete":
        count = len(args.get("paths", []))
        return f"Move {count} item{'s' if count != 1 else ''} to the Recycle Bin. Confirm?"
    if request.tool == "edit_file":
        return f"Change {Path(str(args.get('path', ''))).name} as shown. Confirm?"
    if request.tool == "close_app":
        return f"Close {args.get('app', 'the app')}? It may ask you to save first. Confirm?"
    if request.tool == "open_app":
        return f"Open {Path(str(args.get('path', ''))).name} in {args.get('app', 'the app')}. Confirm?"
    if request.tool == BUDGET_TOOL:
        when = "today" if args.get("period") == "day" else "this month"
        return f"Keep using Gemini past your budget for {when}? Confirm?"
    return f"Allow {request.tool.replace('_', ' ')}? Confirm?"


class ApprovalBroker:
    def __init__(self, send: Callable[[BaseModel], Awaitable[None]], timeout_s: int = 60) -> None:
        self._send = send
        self.timeout_s = timeout_s
        self._pending: dict[str, tuple[asyncio.Future[ApprovalOutcome], bool]] = {}

    @property
    def pending_count(self) -> int:
        return len(self._pending)

    async def request(self, request: ApprovalRequest) -> ApprovalOutcome:
        request_id = uuid.uuid4().hex
        future: asyncio.Future[ApprovalOutcome] = asyncio.get_running_loop().create_future()
        self._pending[request_id] = (future, request.gate.allow_always_option)
        args: dict[str, Any] = redact(request.args)
        await self._send(ev.ApprovalRequested(payload=ev.ApprovalRequestedPayload(
            request_id=request_id, tool=request.tool, args=args,
            reason="; ".join(request.gate.reasons),
            model_note=redact_text(request.reason)[:MODEL_NOTE_LIMIT] if request.reason.strip() else None,
            risk_tier=int(request.gate.tier), untrusted_warning=request.gate.untrusted_warning,
            allow_always_option=request.gate.allow_always_option, timeout_s=self.timeout_s,
            readback=readback(request),
            preview=redact_text(request.preview) if request.preview else None,
        )))
        try:
            return await future
        finally:
            self._pending.pop(request_id, None)

    def resolve(self, response: ev.ApprovalResponsePayload) -> bool:
        entry = self._pending.get(response.request_id)
        if entry is None or entry[0].done():
            return False
        future, allow_always = entry
        choice = response.choice
        if choice == "always_allow" and not allow_always:
            choice = "approve"  # "always allow" was not offered for this action: one-time approval only
        future.set_result(ApprovalOutcome(choice, response.edited_args))
        return True

    def cancel_all(self) -> None:
        for future, _ in list(self._pending.values()):
            if not future.done():
                future.set_result(ApprovalOutcome("deny"))
