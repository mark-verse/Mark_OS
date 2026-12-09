from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

from jarvis.audit.log import AuditLog
from jarvis.audit.undo import UndoJournal
from jarvis.safety.path_guard import PathGuard
from jarvis.safety.policy import PolicyEngine, RequestContext
from jarvis.storage.db import open_database
from jarvis.tools.executor import ApprovalOutcome, ApprovalRequest, ToolExecutor
from jarvis.tools.registry import ToolRegistry
from jarvis.tools.reminders import register_reminder_tools


async def test_create_list_cancel_and_undo(tmp_path: Path) -> None:
    conn = open_database(tmp_path / "t.db")
    registry = ToolRegistry()
    register_reminder_tools(registry, conn)

    async def approver(_: ApprovalRequest) -> ApprovalOutcome:
        return ApprovalOutcome("deny")

    ex = ToolExecutor(registry, PolicyEngine(PathGuard([tmp_path])), AuditLog(conn), UndoJournal(conn),
                      approver)
    due = (datetime.now().astimezone() + timedelta(hours=2)).isoformat()
    made = await ex.execute("create_reminder", {"text": "Call Mom", "due_at": due}, RequestContext())
    assert made.status == "ok"
    reminder_id = made.data["reminder_id"]
    assert "Call Mom" in (await ex.execute("list_reminders", {}, RequestContext())).summary
    cancelled = await ex.execute("cancel_reminder", {"reminder_id": reminder_id}, RequestContext())
    assert cancelled.status == "ok"
    assert (await ex.execute("list_reminders", {}, RequestContext())).summary == "No reminders."
    assert await ex.undo_last() == "Reminder restored."
    assert "Call Mom" in (await ex.execute("list_reminders", {}, RequestContext())).summary


async def test_past_due_time_rejected(tmp_path: Path) -> None:
    conn = open_database(tmp_path / "t.db")
    registry = ToolRegistry()
    register_reminder_tools(registry, conn)

    async def approver(_: ApprovalRequest) -> ApprovalOutcome:
        return ApprovalOutcome("deny")

    ex = ToolExecutor(registry, PolicyEngine(PathGuard([tmp_path])), AuditLog(conn), UndoJournal(conn),
                      approver)
    past = (datetime.now().astimezone() - timedelta(minutes=5)).isoformat()
    r = await ex.execute("create_reminder", {"text": "x", "due_at": past}, RequestContext())
    assert r.status == "error"
