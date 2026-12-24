from __future__ import annotations

from pathlib import Path

import pytest

from jarvis.audit.log import AuditLog
from jarvis.audit.undo import UndoJournal
from jarvis.safety.path_guard import PathGuard
from jarvis.safety.policy import PolicyEngine, RequestContext
from jarvis.storage.db import open_database
from jarvis.tools import clipboard
from jarvis.tools.executor import ApprovalOutcome, ApprovalRequest, ToolExecutor
from jarvis.tools.registry import ToolRegistry


class FakeClipboard:
    def __init__(self) -> None:
        self.text = "original"

    def read_clipboard(self) -> str:
        return self.text

    def write_clipboard(self, text: str) -> None:
        self.text = text


async def test_clipboard_read_write_undo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeClipboard()
    monkeypatch.setattr(clipboard, "get_platform", lambda: fake)
    registry = ToolRegistry()
    clipboard.register_clipboard_tools(registry)

    async def approver(_: ApprovalRequest) -> ApprovalOutcome:
        return ApprovalOutcome("deny")

    conn = open_database(tmp_path / "t.db")
    ex = ToolExecutor(registry, PolicyEngine(PathGuard([tmp_path])), AuditLog(conn), UndoJournal(conn),
                      approver)
    read = await ex.execute("read_clipboard", {}, RequestContext(ai_sharing="none"))
    assert read.status == "ok" and "original" in read.summary
    assert "<untrusted_data>" in read.as_tool_result_text()
    wrote = await ex.execute("write_clipboard", {"text": "hello"}, RequestContext())
    assert wrote.status == "ok" and fake.text == "hello"
    assert "Restored" in await ex.undo_last()
    assert fake.text == "original"
