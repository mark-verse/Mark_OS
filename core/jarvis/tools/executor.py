"""Safety-gated tool execution: validate -> gate -> audit(before) -> approve? -> run -> audit(after).

Every tool call goes through `ToolExecutor.execute`. Nothing runs without passing the policy engine.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import ValidationError

from jarvis.audit.log import AuditLog
from jarvis.audit.undo import UndoJournal
from jarvis.safety.permissions import PermissionStore
from jarvis.safety.policy import GateResult, PolicyEngine, RequestContext
from jarvis.safety.tiers import Decision, RiskTier
from jarvis.tools.registry import ToolRegistry, ToolSpec


@dataclass(frozen=True)
class ApprovalRequest:
    tool: str
    args: dict[str, Any]
    gate: GateResult
    reason: str
    preview: str | None = None  # e.g. the diff of an edit, or the files a delete would remove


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
    untrusted: bool = False  # the summary holds text from files, web pages or the clipboard

    def as_tool_result_text(self) -> str:
        """Text returned to the model. External content is wrapped as untrusted data (the window shows the
        plain summary)."""
        if self.untrusted:
            return f"[{self.status}] <untrusted_data>\n{self.summary}\n</untrusted_data>"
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
            args = spec.input_model.model_validate(raw_args).model_dump(mode="json")
        except ValidationError as exc:
            return ExecutionResult("error", f"invalid arguments: {exc.errors()[0]['msg']}")

        gate = self.policy.evaluate(spec.meta, args, ctx)
        call_id = self.audit.begin(name, args, int(gate.tier), gate.decision.value, ctx.untrusted_context,
                                   request_id=ctx.request_id)

        if gate.decision is Decision.BLOCK:
            summary = "Blocked by safety policy: " + "; ".join(gate.reasons)
            self.audit.finish(call_id, "blocked", summary)
            return ExecutionResult("blocked", summary, call_id)

        if gate.decision is Decision.ASK and gate.allow_always_option and self.permissions \
                and self.permissions.is_allowed(name, args):
            self.audit.set_decision(call_id, "approved", "always_allow_rule")
            return await self._run(spec, args, call_id, ctx)

        if gate.decision is Decision.ASK:
            preview = await self._preview(spec, args)
            outcome = await self._ask(ApprovalRequest(name, args, gate, reason, preview))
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
            args = spec.input_model.model_validate(edited).model_dump(mode="json")
        except ValidationError as exc:
            return ExecutionResult("error", f"invalid edited arguments: {exc.errors()[0]['msg']}")
        gate = self.policy.evaluate(spec.meta, args, ctx)
        call_id = self.audit.begin(spec.name, args, int(gate.tier), gate.decision.value,
                                   ctx.untrusted_context, request_id=ctx.request_id)
        if gate.decision is Decision.BLOCK:
            summary = "Blocked by safety policy: " + "; ".join(gate.reasons)
            self.audit.finish(call_id, "blocked", summary)
            return ExecutionResult("blocked", summary, call_id)
        self.audit.set_decision(call_id, "approved", "user_edit")
        return await self._run(spec, args, call_id, ctx)

    async def _preview(self, spec: ToolSpec, args: dict[str, Any]) -> str | None:
        """The card's preview. A preview that fails or is slow is left out; the card still shows."""
        if spec.preview is None:
            return None
        try:
            return await asyncio.wait_for(spec.preview(spec.input_model.model_validate(args)),
                                          timeout=_PREVIEW_TIMEOUT_S)
        except asyncio.CancelledError:
            raise
        except Exception:
            return None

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
        if result.untrusted:
            ctx.untrusted_context = True  # provenance: later risky calls in this request get flagged
        return ExecutionResult("ok", result.summary, call_id, result.data, untrusted=result.untrusted)

    # -- undo (owner-initiated only: never offered to the model as a tool) ------------------------------

    async def undo_request(self) -> UndoReport:
        """Reverse every pending action of the most recent request that still has one, newest first.

        A step that fails is reported and stays pending, so the owner can fix the cause and ask again.
        """
        return await self._undo_entries(self.undo.latest_request_entries())

    async def undo_call(self, tool_call_id: str) -> UndoReport:
        """Reverse one action (the undo button on an activity entry)."""
        entry = self.undo.entry_for_call(tool_call_id)
        return await self._undo_entries([entry] if entry is not None else [])

    async def undo_last(self) -> str:
        """The single most recent action. Kept for callers that undo one step at a time."""
        pending = self.undo.pending(limit=1)
        if not pending:
            return "Nothing to undo."
        report = await self._undo_entries(pending)
        return report.failed[0] if report.failed else report.undone[0]

    async def _undo_entries(self, entries: list[dict[str, Any]]) -> UndoReport:
        report = UndoReport()
        undo_request_id = uuid.uuid4().hex
        for entry in entries:
            inverse = dict(entry["inverse"])
            tool = str(inverse.get("tool", "?"))
            details = {k: v for k, v in inverse.items() if k != "tool"}
            call_id = self.audit.begin(f"undo:{tool}", details, int(RiskTier.REVERSIBLE), "allow", False,
                                       request_id=undo_request_id)
            spec = self.registry.get(tool)
            try:
                if spec is None or spec.undo_handler is None:
                    raise ValueError(f"{tool.replace('_', ' ')} cannot be undone")
                outside = [k for k in _INVERSE_PATH_KEYS
                           if k in inverse and not self.policy.path_guard.check(str(inverse[k])).allowed]
                if outside:
                    raise PermissionError(f"{_label(inverse)} is outside your allowed folders now")
                message = await spec.undo_handler(inverse)
            except asyncio.CancelledError:
                self.audit.finish(call_id, "cancelled", "Cancelled.")
                raise
            except Exception as exc:  # an undo that fails is reported, never claimed as done
                self.audit.finish(call_id, "error", "", error=str(exc))
                report.failed.append(str(exc))
                continue
            self.undo.mark_undone(entry["id"])
            self.audit.finish(call_id, "ok", message)
            report.undone.append(message)
        return report


_INVERSE_PATH_KEYS = ("from", "to", "path")
_PREVIEW_TIMEOUT_S = 5.0


def _label(inverse: dict[str, Any]) -> str:
    for key in _INVERSE_PATH_KEYS:
        if key in inverse:
            return str(inverse[key])
    return str(inverse.get("tool", "this action"))


@dataclass
class UndoReport:
    undone: list[str] = field(default_factory=list)  # one line per reversed action
    failed: list[str] = field(default_factory=list)  # why each remaining action could not be reversed

    @property
    def nothing(self) -> bool:
        return not self.undone and not self.failed
