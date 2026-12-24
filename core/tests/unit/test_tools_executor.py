"""Tool registry + safety-gated executor + audit log + undo journal (temp dirs only)."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from pydantic import BaseModel

from jarvis.audit.log import AuditLog
from jarvis.audit.undo import UndoJournal
from jarvis.safety.path_guard import PathGuard
from jarvis.safety.policy import PolicyEngine, RequestContext
from jarvis.safety.tiers import RiskTier
from jarvis.storage.db import open_database
from jarvis.tools.executor import ApprovalOutcome, ApprovalRequest, ToolExecutor
from jarvis.tools.files import register_file_tools
from jarvis.tools.registry import ToolRegistry, ToolResult, ToolSpec


class CmdInput(BaseModel):
    command: str


def _build(tmp_path: Path, choice: str = "approve", delay: float = 0.0):  # type: ignore[no-untyped-def]
    root = tmp_path / "root"
    (root / "Downloads").mkdir(parents=True)
    conn = open_database(tmp_path / "t.db")
    registry = ToolRegistry()
    register_file_tools(registry)
    ran: list[str] = []

    async def fake_shell(args: CmdInput) -> ToolResult:
        ran.append(args.command)
        return ToolResult(summary="ran")

    registry.register(ToolSpec("run_command", "shell", CmdInput, fake_shell, RiskTier.CONSEQUENTIAL))
    asked: list[ApprovalRequest] = []

    async def approver(req: ApprovalRequest) -> ApprovalOutcome:
        asked.append(req)
        await asyncio.sleep(delay)
        return ApprovalOutcome(choice)  # type: ignore[arg-type]

    executor = ToolExecutor(registry, PolicyEngine(PathGuard([root])), AuditLog(conn),
                            UndoJournal(conn), approver, approval_timeout_s=0.2)
    return executor, root, ran, asked, conn


async def test_move_is_audited_and_undoable(tmp_path: Path) -> None:
    executor, root, _, asked, conn = _build(tmp_path)
    (root / "Downloads" / "a.pdf").write_text("x")
    (root / "Downloads" / "pdf").mkdir()
    ctx = RequestContext(user_text="organize downloads")
    result = await executor.execute("move", {"source": str(root / "Downloads" / "a.pdf"),
                                             "destination": str(root / "Downloads" / "pdf")}, ctx)
    assert result.status == "ok" and not asked  # Tier 1 runs without asking
    assert (root / "Downloads" / "pdf" / "a.pdf").exists()
    row = AuditLog(conn).recent()[0]
    assert row["status"] == "ok" and row["finished_at"] and row["risk_tier"] == 1
    assert (await executor.undo_last()).startswith("Moved a.pdf back")
    assert (root / "Downloads" / "a.pdf").exists()
    assert await executor.undo_last() == "Nothing to undo."


async def test_blocked_command_never_runs(tmp_path: Path) -> None:
    executor, _, ran, asked, conn = _build(tmp_path)
    result = await executor.execute("run_command", {"command": "rm -rf ~"}, RequestContext())
    assert result.status == "blocked" and ran == [] and asked == []
    assert AuditLog(conn).recent()[0]["status"] == "blocked"


async def test_tier2_asks_and_deny_prevents_execution(tmp_path: Path) -> None:
    executor, _, ran, asked, _ = _build(tmp_path, choice="deny")
    result = await executor.execute("run_command", {"command": "npm run dev"}, RequestContext())
    assert result.status == "denied" and ran == [] and len(asked) == 1


async def test_tier2_approved_runs(tmp_path: Path) -> None:
    executor, _, ran, _, _ = _build(tmp_path, choice="approve")
    result = await executor.execute("run_command", {"command": "npm run dev"}, RequestContext())
    assert result.status == "ok" and ran == ["npm run dev"]


async def test_approval_timeout_counts_as_deny(tmp_path: Path) -> None:
    executor, _, ran, _, _ = _build(tmp_path, choice="approve", delay=1.0)
    result = await executor.execute("run_command", {"command": "npm run dev"}, RequestContext())
    assert result.status == "denied" and ran == []


async def test_path_outside_roots_blocked(tmp_path: Path) -> None:
    executor, _, _, _, _ = _build(tmp_path)
    (tmp_path / "elsewhere").mkdir()
    result = await executor.execute("list_dir", {"path": str(tmp_path / "elsewhere")}, RequestContext())
    assert result.status == "blocked"


async def test_list_dir_output_marked_untrusted(tmp_path: Path) -> None:
    executor, root, _, _, _ = _build(tmp_path)
    result = await executor.execute("list_dir", {"path": str(root / "Downloads")}, RequestContext())
    assert result.status == "ok" and result.untrusted
    # The AI gets file and web text wrapped as data; the window shows the plain summary.
    assert result.as_tool_result_text().startswith("[ok] <untrusted_data>\n")
    assert result.as_tool_result_text().endswith("\n</untrusted_data>")
    assert "<untrusted_data>" not in result.summary


async def test_unknown_tool_and_bad_args(tmp_path: Path) -> None:
    executor, _, _, _, _ = _build(tmp_path)
    assert (await executor.execute("nope", {}, RequestContext())).status == "error"
    assert (await executor.execute("move", {"source": 1}, RequestContext())).status == "error"


def test_registry_definitions_and_tier1_requires_undo() -> None:
    registry = ToolRegistry()
    register_file_tools(registry)
    names = {d["name"] for d in registry.definitions()}
    assert {"list_dir", "move"} <= names
    assert all("input_schema" in d for d in registry.definitions())

    async def f(_: CmdInput) -> ToolResult:
        return ToolResult("x")

    with pytest.raises(ValueError):
        registry.register(ToolSpec("bad", "x", CmdInput, f, RiskTier.REVERSIBLE, reversible=True))
