"""'Always allow this exact action': exact matches only, never for email or after untrusted content."""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel

from jarvis.audit.log import AuditLog
from jarvis.audit.undo import UndoJournal
from jarvis.safety.path_guard import PathGuard
from jarvis.safety.permissions import PermissionStore
from jarvis.safety.policy import PolicyEngine, RequestContext
from jarvis.safety.tiers import RiskTier
from jarvis.storage.db import open_database
from jarvis.tools.executor import ApprovalOutcome, ApprovalRequest, ToolExecutor
from jarvis.tools.registry import ToolRegistry, ToolResult, ToolSpec


class CmdInput(BaseModel):
    command: str


class EmailInput(BaseModel):
    to: list[str]
    body: str


def _setup(tmp_path: Path):  # type: ignore[no-untyped-def]
    conn = open_database(tmp_path / "t.db")
    registry = ToolRegistry()

    async def run(_: BaseModel) -> ToolResult:
        return ToolResult("done")

    registry.register(ToolSpec("run_command", "shell", CmdInput, run, RiskTier.CONSEQUENTIAL))
    registry.register(ToolSpec("send_email", "email", EmailInput, run, RiskTier.CONSEQUENTIAL))
    asked: list[ApprovalRequest] = []

    async def approver(req: ApprovalRequest) -> ApprovalOutcome:
        asked.append(req)
        return ApprovalOutcome("always_allow")

    ex = ToolExecutor(registry, PolicyEngine(PathGuard([tmp_path])), AuditLog(conn), UndoJournal(conn),
                      approver, permissions=PermissionStore(conn))
    return ex, asked


async def test_exact_command_remembered(tmp_path: Path) -> None:
    ex, asked = _setup(tmp_path)
    assert (await ex.execute("run_command", {"command": "npm test"}, RequestContext())).status == "ok"
    assert (await ex.execute("run_command", {"command": "npm test"}, RequestContext())).status == "ok"
    assert len(asked) == 1  # second identical call did not ask
    await ex.execute("run_command", {"command": "npm test -- --watch"}, RequestContext())
    assert len(asked) == 2  # different arguments ask again


async def test_never_remembered_for_email_or_untrusted(tmp_path: Path) -> None:
    ex, asked = _setup(tmp_path)
    args = {"to": ["priya@example.com"], "body": "I'll join at 4"}
    ctx = RequestContext(user_text="email priya@example.com")
    await ex.execute("send_email", args, ctx)
    await ex.execute("send_email", args, ctx)
    assert len(asked) == 2
    untrusted = RequestContext(untrusted_context=True)
    await ex.execute("run_command", {"command": "npm run build"}, untrusted)
    await ex.execute("run_command", {"command": "npm run build"}, untrusted)
    assert len(asked) == 4
