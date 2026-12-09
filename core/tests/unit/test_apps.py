from __future__ import annotations

from pathlib import Path

import pytest

from jarvis.audit.log import AuditLog
from jarvis.audit.undo import UndoJournal
from jarvis.safety.path_guard import PathGuard
from jarvis.safety.policy import PolicyEngine, RequestContext
from jarvis.storage.db import open_database
from jarvis.tools import apps
from jarvis.tools.executor import ApprovalOutcome, ApprovalRequest, ToolExecutor
from jarvis.tools.registry import ToolRegistry


class FakePlatform:
    def __init__(self) -> None:
        self.opened: list[str] = []

    def open_path(self, path: Path) -> None:
        self.opened.append(str(path))

    def open_url(self, url: str) -> None:
        self.opened.append(url)


@pytest.fixture
def setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):  # type: ignore[no-untyped-def]
    fake = FakePlatform()
    monkeypatch.setattr(apps, "get_platform", lambda: fake)
    root = tmp_path / "root"
    root.mkdir()
    registry = ToolRegistry()
    apps.register_app_tools(registry)
    asked: list[ApprovalRequest] = []

    async def approver(req: ApprovalRequest) -> ApprovalOutcome:
        asked.append(req)
        return ApprovalOutcome("deny")

    conn = open_database(tmp_path / "t.db")
    ex = ToolExecutor(registry, PolicyEngine(PathGuard([root])), AuditLog(conn), UndoJournal(conn), approver)
    return ex, root, fake, asked


async def test_open_document_runs_without_asking(setup) -> None:  # type: ignore[no-untyped-def]
    ex, root, fake, asked = setup
    (root / "lease.pdf").write_bytes(b"%PDF")
    r = await ex.execute("open_file", {"path": str(root / "lease.pdf")}, RequestContext())
    assert r.status == "ok" and fake.opened == [str(root / "lease.pdf")] and not asked


@pytest.mark.parametrize("name", ["setup.exe", "run.bat", "x.ps1", "y.lnk", "z.vbs"])
async def test_open_executable_needs_approval(setup, name: str) -> None:  # type: ignore[no-untyped-def]
    ex, root, fake, asked = setup
    (root / name).write_text("x")
    r = await ex.execute("open_file", {"path": str(root / name)}, RequestContext())
    assert r.status == "denied" and fake.opened == [] and len(asked) == 1


async def test_open_url_http_only(setup) -> None:  # type: ignore[no-untyped-def]
    ex, _, fake, _ = setup
    assert (await ex.execute("open_url", {"url": "https://example.com"}, RequestContext())).status == "ok"
    bad = await ex.execute("open_url", {"url": "file:///C:/Windows/System32/cmd.exe"}, RequestContext())
    assert bad.status == "error" and fake.opened == ["https://example.com"]
