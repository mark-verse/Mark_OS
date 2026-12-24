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


class AppPlatform(FakePlatform):
    def __init__(self) -> None:
        super().__init__()
        self.apps: list[tuple[str, str]] = []

    def open_app(self, name: str, path: Path | None, extra: dict[str, str]) -> str:
        self.apps.append(("open", f"{name}|{path}"))
        return f"Opened {name}"

    def focus_window(self, query: str, extra: dict[str, str]) -> str:
        self.apps.append(("focus", query))
        return f"Switched to {query}"

    def close_app(self, name: str, extra: dict[str, str]) -> str:
        self.apps.append(("close", name))
        return f"Asked {name} to close"


@pytest.fixture
def app_setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):  # type: ignore[no-untyped-def]
    fake = AppPlatform()
    monkeypatch.setattr(apps, "get_platform", lambda: fake)
    root = tmp_path / "root"
    root.mkdir()
    registry = ToolRegistry()
    apps.register_app_tools(registry)
    asked: list[ApprovalRequest] = []

    async def approver(req: ApprovalRequest) -> ApprovalOutcome:
        asked.append(req)
        return ApprovalOutcome("approve")

    conn = open_database(tmp_path / "t.db")
    ex = ToolExecutor(registry, PolicyEngine(PathGuard([root])), AuditLog(conn), UndoJournal(conn), approver)
    return ex, root, fake, asked


async def test_open_and_focus_apps_run_without_asking(app_setup) -> None:  # type: ignore[no-untyped-def]
    ex, root, fake, asked = app_setup
    project = root / "Mark OS"
    project.mkdir()
    opened = await ex.execute("open_app", {"app": "VS Code", "path": str(project)}, RequestContext())
    focused = await ex.execute("focus_window", {"query": "VS Code"}, RequestContext())
    assert opened.status == "ok" and focused.status == "ok" and not asked
    assert fake.apps == [("open", f"VS Code|{project}"), ("focus", "VS Code")]


async def test_close_app_asks_first(app_setup) -> None:  # type: ignore[no-untyped-def]
    ex, root, fake, asked = app_setup
    result = await ex.execute("close_app", {"app": "Notepad"}, RequestContext())
    assert result.status == "ok" and len(asked) == 1 and fake.apps == [("close", "Notepad")]
    assert asked[0].gate.tier == 2


async def test_open_app_path_must_be_inside_allowed_folders(app_setup, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    ex, root, fake, asked = app_setup
    outside = tmp_path / "elsewhere.txt"
    outside.write_text("x")
    result = await ex.execute("open_app", {"app": "notepad", "path": str(outside)}, RequestContext())
    assert result.status == "blocked" and fake.apps == []


async def test_open_app_on_other_platforms_says_windows_only(tmp_path: Path) -> None:
    from jarvis.platform.base import GenericPlatform

    registry = ToolRegistry()
    apps.register_app_tools(registry)
    conn = open_database(tmp_path / "t.db")

    async def approver(req: ApprovalRequest) -> ApprovalOutcome:
        return ApprovalOutcome("approve")

    engine = PolicyEngine(PathGuard([tmp_path]))
    ex = ToolExecutor(registry, engine, AuditLog(conn), UndoJournal(conn), approver)
    import jarvis.tools.apps as apps_module

    original = apps_module.get_platform
    apps_module.get_platform = GenericPlatform  # type: ignore[assignment]
    try:
        result = await ex.execute("open_app", {"app": "notepad"}, RequestContext())
    finally:
        apps_module.get_platform = original
    assert result.status == "error" and "Windows" in result.summary
