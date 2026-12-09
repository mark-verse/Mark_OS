"""Safety-gated tool execution: validate -> gate -> audit(before) -> approve? -> run -> audit(after).

Every tool call goes through `ToolExecutor.execute`. Nothing runs without passing the policy engine.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import ValidationError

from jarvis.audit.log import AuditLog
from jarvis.audit.undo import UndoJournal
from jarvis.safety.permissions import PermissionStore
from jarvis.safety.policy import GateResult, PolicyEngine, RequestContext
from jarvis.safety.tiers import Decision
from jarvis.tools.registry import ToolRegistry, ToolSpec


@dataclass(frozen=True)
class ApprovalRequest:
    tool: str
    args: dict[str, Any]
    gate: GateResult
    reason: str


@dataclass(frozen=True)
class ApprovalOutcome:
    choice: Literal["approve", "edit", "deny", "always_allow"]
    edited_args: dict[str, Any] | None = None


Approver = Callable[[ApprovalRequest], Awaitable[ApprovalOutcome]]


@dataclass(frozen=True)
class ExecutionResult:
    status: Literal["ok", "error", "denied", "blocked", "cancelled"]
    summary: str
    tool_call_id: str | None = None
    data: Any = None

    def as_tool_result_text(self) -> str:
        """Text returned to the model. External content is wrapped as untrusted data."""
        return f"[{self.status}] {self.summary}"


class ToolExecutor:
    def __init__(self, registry: ToolRegistry, policy: PolicyEngine, audit: AuditLog,
                 undo: UndoJournal, approver: Approver, approval_timeout_s: float = 60.0,
                 permissions: PermissionStore | None = None) -> None:
        self.registry, self.policy, self.audit, self.undo = registry, policy, audit, undo
        self.approver = approver
        self.permissions = permissions
        self.approval_timeout_s = approval_timeout_s

    async def execute(self, name: str, raw_args: dict[str, Any], ctx: RequestContext,
                      reason: str = "") -> ExecutionResult:
        spec = self.registry.get(name)
        if spec is None:
            return ExecutionResult("error", f"unknown tool '{name}'")
        try:
            args = spec.input_model.model_validate(raw_args).model_dump()
        except ValidationError as exc:
            return ExecutionResult("error", f"invalid arguments: {exc.errors()[0]['msg']}")

        gate = self.policy.evaluate(spec.meta, args, ctx)
        call_id = self.audit.begin(name, args, int(gate.tier), gate.decision.value, ctx.untrusted_context)

        if gate.decision is Decision.BLOCK:
            summary = "Blocked by safety policy: " + "; ".join(gate.reasons)
            self.audit.finish(call_id, "blocked", summary)
            return ExecutionResult("blocked", summary, call_id)

        if gate.decision is Decision.ASK and gate.allow_always_option and self.permissions \
                and self.permissions.is_allowed(name, args):
            self.audit.set_decision(call_id, "approved", "always_allow_rule")
            return await self._run(spec, args, call_id, ctx)

        if gate.decision is Decision.ASK:
            outcome = await self._ask(ApprovalRequest(name, args, gate, reason))
            if outcome.choice == "deny":
                self.audit.set_decision(call_id, "denied", "user")
                self.audit.finish(call_id, "denied", "User denied the action.")
                return ExecutionResult("denied", "User denied the action.", call_id)
            if outcome.choice == "edit" and outcome.edited_args is not None:
                # Edited parameters are re-validated and re-gated: an edit cannot bypass the policy.
                self.audit.set_decision(call_id, "edited", "user")
                self.audit.finish(call_id, "edited", "User edited the parameters.")
                return await self._rerun_edited(spec, outcome.edited_args, ctx, reason)
            if outcome.choice == "always_allow" and gate.allow_always_option and self.permissions:
                self.permissions.allow(name, args)
            self.audit.set_decision(call_id, "approved", "user")

        return await self._run(spec, args, call_id, ctx)

    async def _rerun_edited(self, spec: ToolSpec, edited: dict[str, Any], ctx: RequestContext,
                            reason: str) -> ExecutionResult:
        try:
            args = spec.input_model.model_validate(edited).model_dump()
        except ValidationError as exc:
            return ExecutionResult("error", f"invalid edited arguments: {exc.errors()[0]['msg']}")
        gate = self.policy.evaluate(spec.meta, args, ctx)
        call_id = self.audit.begin(spec.name, args, int(gate.tier), gate.decision.value,
                                   ctx.untrusted_context)
        if gate.decision is Decision.BLOCK:
            summary = "Blocked by safety policy: " + "; ".join(gate.reasons)
            self.audit.finish(call_id, "blocked", summary)
            return ExecutionResult("blocked", summary, call_id)
        self.audit.set_decision(call_id, "approved", "user_edit")
        return await self._run(spec, args, call_id, ctx)

    async def _ask(self, request: ApprovalRequest) -> ApprovalOutcome:
        try:
            return await asyncio.wait_for(self.approver(request), timeout=self.approval_timeout_s)
        except TimeoutError:
            return ApprovalOutcome("deny")  # no answer within the timeout counts as Deny

    async def _run(self, spec: ToolSpec, args: dict[str, Any], call_id: str,
                   ctx: RequestContext) -> ExecutionResult:
        try:
            result = await asyncio.wait_for(spec.func(spec.input_model.model_validate(args)),
                                            timeout=spec.timeout_s)
        except asyncio.CancelledError:
            self.audit.finish(call_id, "cancelled", "Cancelled.")
            raise
        except TimeoutError:
            self.audit.finish(call_id, "error", "", error=f"timed out after {spec.timeout_s}s")
            return ExecutionResult("error", f"timed out after {spec.timeout_s}s", call_id)
        except Exception as exc:  # tool failures are reported, never claimed as success
            self.audit.finish(call_id, "error", "", error=str(exc))
            return ExecutionResult("error", f"failed: {exc}", call_id)
        if spec.reversible and result.inverse is not None:
            self.undo.record(call_id, {"tool": spec.name, **result.inverse})
        self.audit.finish(call_id, "ok", result.summary)
        summary = result.summary
        if result.untrusted:
            ctx.untrusted_context = True  # provenance: later risky calls in this request get flagged
            summary = f"<untrusted_data>\n{summary}\n</untrusted_data>"
        return ExecutionResult("ok", summary, call_id, result.data)

    async def undo_last(self) -> str:
        pending = self.undo.pending(limit=1)
        if not pending:
            return "Nothing to undo."
        entry = pending[0]
        spec = self.registry.get(entry["inverse"]["tool"])
        if spec is None or spec.undo_handler is None:
            return "That action cannot be undone."
        message = await spec.undo_handler(entry["inverse"])
        self.undo.mark_undone(entry["id"])
        return message
