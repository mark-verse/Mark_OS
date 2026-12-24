"""run_command: foreground runs wait and report; background runs start in their own window and return."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from jarvis.audit.log import AuditLog
from jarvis.audit.undo import UndoJournal
from jarvis.platform import windows
from jarvis.platform.windows import WindowsPlatform
from jarvis.safety.path_guard import PathGuard
from jarvis.safety.policy import PolicyEngine, RequestContext
from jarvis.storage.db import open_database
from jarvis.tools.executor import ApprovalOutcome, ApprovalRequest, ToolExecutor
from jarvis.tools.registry import ToolRegistry
from jarvis.tools.shell import register_shell_tool, scrubbed_env

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="uses POSIX shell commands")


async def _no_card(request: ApprovalRequest) -> ApprovalOutcome:
    raise AssertionError(f"unexpected approval card for {request.tool}")


def _executor(tmp_path: Path, allowlist: list[str]) -> ToolExecutor:
    registry = ToolRegistry()
    register_shell_tool(registry, timeout_s=5.0, output_limit=500)
    conn = open_database(tmp_path / "t.db")
    engine = PolicyEngine(PathGuard([tmp_path]), shell_allowlist=allowlist)
    return ToolExecutor(registry, engine, AuditLog(conn), UndoJournal(conn), _no_card)


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


@posix_only
async def test_background_command_returns_at_once(tmp_path: Path) -> None:
    ex = _executor(tmp_path, ["sleep 5"])
    started = time.monotonic()
    result = await ex.execute("run_command", {"command": "sleep 5", "background": True}, RequestContext())
    try:
        assert result.status == "ok" and time.monotonic() - started < 2
        pid = result.data["pid"]
        assert _alive(pid) and f"process id {pid}" in result.summary and "own window" in result.summary
    finally:
        os.killpg(result.data["pid"], signal.SIGTERM)


@posix_only
async def test_foreground_command_still_waits_and_reports_exit_code(tmp_path: Path) -> None:
    ex = _executor(tmp_path, ["echo done; exit 3"])
    ctx = RequestContext(ai_sharing="none")
    result = await ex.execute("run_command", {"command": "echo done; exit 3"}, ctx)
    assert result.status == "ok" and result.data == {"exit_code": 3}
    assert "exit code 3" in result.summary and "done" in result.summary


@posix_only
async def test_allowlisted_background_command_runs_without_a_card(tmp_path: Path) -> None:
    ex = _executor(tmp_path, ["sleep 3"])
    result = await ex.execute("run_command", {"command": "sleep 3", "background": True, "cwd": str(tmp_path)},
                              RequestContext(ai_sharing="free"))  # no output reaches the AI: no privacy card
    os.killpg(result.data["pid"], signal.SIGTERM)
    assert result.status == "ok"


def test_windows_background_opens_a_new_console(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    class FakePopen:
        pid = 4242

        def __init__(self, argv: list[str], **kwargs: Any) -> None:
            seen["argv"], seen["kwargs"] = argv, kwargs

    monkeypatch.setattr(windows.subprocess, "Popen", FakePopen)
    platform = WindowsPlatform()
    argv = platform.shell_argv("npm run dev", keep_open=True)
    env = scrubbed_env()
    assert platform.start_background(argv, "C:\\Projects\\site", env) == 4242
    assert seen["argv"] == ["powershell.exe", "-NoProfile", "-NoExit", "-Command", "npm run dev"]
    kwargs = seen["kwargs"]
    assert kwargs["creationflags"] == 0x10 | 0x200  # CREATE_NEW_CONSOLE | CREATE_NEW_PROCESS_GROUP
    assert kwargs["env"] == env and kwargs["cwd"] == "C:\\Projects\\site"
    assert kwargs["stdin"] is subprocess.DEVNULL
    assert "-NonInteractive" in platform.shell_argv("dir")  # foreground runs stay non-interactive
