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


def test_rules_show_a_summary_and_revoke_removes_one(tmp_path: Path) -> None:
    store = PermissionStore(open_database(tmp_path / "p.db"))
    secret = "AIzaSy" + "x" * 33
    store.allow("run_command", {"command": f"deploy --key {secret}"})
    store.allow("open_app", {"app": "VS Code", "path": "C:/Users/me/Documents/site"})
    rules = store.rules()
    assert [r["tool"] for r in rules] == ["open_app", "run_command"]  # newest first
    assert rules[1]["summary"].startswith("deploy --key") and secret not in rules[1]["summary"]
    assert "VS Code" in rules[0]["summary"] and rules[0]["created_at"]
    assert store.revoke(rules[1]["id"]) and not store.revoke("no-such-rule")
    assert [r["tool"] for r in store.rules()] == ["open_app"]
    assert not store.is_allowed("run_command", {"command": f"deploy --key {secret}"})
    assert store.is_allowed("open_app", {"app": "VS Code", "path": "C:/Users/me/Documents/site"})
