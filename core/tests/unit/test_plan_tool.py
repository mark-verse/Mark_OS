"""update_plan: the checklist the model keeps for tasks with several steps."""

from __future__ import annotations

from pathlib import Path

from jarvis.audit.log import AuditLog
from jarvis.audit.undo import UndoJournal
from jarvis.brain.prompt import build_system_prompt
from jarvis.config import JarvisConfig
from jarvis.safety.path_guard import PathGuard
from jarvis.safety.policy import PolicyEngine, RequestContext
from jarvis.storage.db import open_database
from jarvis.tools.catalog import build_registry
from jarvis.tools.executor import ApprovalOutcome, ApprovalRequest, ToolExecutor


async def _no_card(request: ApprovalRequest) -> ApprovalOutcome:
    raise AssertionError("update_plan never asks")


def _executor(tmp_path: Path) -> ToolExecutor:
    conn = open_database(tmp_path / "t.db")
    return ToolExecutor(build_registry(JarvisConfig(), conn), PolicyEngine(PathGuard([tmp_path])),
                        AuditLog(conn), UndoJournal(conn), _no_card)


async def test_update_plan_reports_progress(tmp_path: Path) -> None:
    steps = [{"text": "Find the report", "status": "done"}, {"text": "Summarize it", "status": "pending"}]
    result = await _executor(tmp_path).execute("update_plan", {"steps": steps}, RequestContext())
    assert result.status == "ok" and "1 of 2" in result.summary
    assert result.data == {"steps": steps}


async def test_update_plan_rejects_more_than_20_steps(tmp_path: Path) -> None:
    steps = [{"text": f"step {n}", "status": "pending"} for n in range(21)]
    result = await _executor(tmp_path).execute("update_plan", {"steps": steps}, RequestContext())
    assert result.status == "error" and "invalid arguments" in result.summary


async def test_update_plan_rejects_unknown_statuses(tmp_path: Path) -> None:
    steps = [{"text": "Find the report", "status": "maybe"}]
    result = await _executor(tmp_path).execute("update_plan", {"steps": steps}, RequestContext())
    assert result.status == "error"


def test_prompt_mentions_update_plan() -> None:
    assert "update_plan" in build_system_prompt("Jarvis")
