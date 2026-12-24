"""The Windows app catalog and helpers (pure functions), plus WindowsPlatform app control with fakes."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from jarvis.config import AppsConfig
from jarvis.platform import windows
from jarvis.platform.windows import WindowsPlatform
from jarvis.platform.windows_apps import (
    PROTECTED_IMAGES,
    AppEntry,
    find_vscode,
    launch_spec,
    pick_window,
    quote_arg,
    resolve_app,
)

SPOTIFY = r"C:\Users\me\AppData\Roaming\Spotify\Spotify.exe"


@pytest.mark.parametrize(("name", "key"), [
    ("VS Code", "vscode"), ("vscode", "vscode"), ("Visual Studio Code", "vscode"), ("code", "vscode"),
    ("the VS Code app", "vscode"), ("notepad", "notepad"), ("Notepad", "notepad"),
    ("file explorer", "explorer"), ("Explorer", "explorer"), ("settings", "settings"),
    ("Windows Settings", "settings"), ("calculator", "calculator"), ("Google Chrome", "chrome"),
    ("terminal", "terminal")])
def test_resolve_app_by_common_names(name: str, key: str) -> None:
    entry = resolve_app(name, {})
    assert entry is not None and entry.key == key


def test_unknown_app_and_extra_entries() -> None:
    assert resolve_app("photoshop", {}) is None
    spotify = resolve_app("Spotify", {"spotify": SPOTIFY})
    assert spotify is not None and spotify.kind == "exe" and spotify.target == SPOTIFY
    assert spotify.image == "Spotify.exe"


@pytest.mark.parametrize("bad", ["Spotify.exe", r"C:\apps\tool.bat", "/usr/bin/spotify", r"C:\apps\run.ps1"])
def test_extra_entries_must_be_absolute_exe_paths(bad: str) -> None:
    with pytest.raises(ValidationError):
        AppsConfig(extra={"tool": bad})
    assert AppsConfig(extra={"Spotify": SPOTIFY}).extra == {"spotify": SPOTIFY}


def test_quote_arg_keeps_one_argument() -> None:
    assert quote_arg(r"C:\My Files\Q3 & Q4.txt") == r'"C:\My Files\Q3 & Q4.txt"'
    assert quote_arg("C:\\") == '"C:\\\\"'  # a trailing backslash must not escape the closing quote
    with pytest.raises(ValueError):
        quote_arg('C:\\a"b')


def test_launch_spec_quotes_paths_and_selects_files_in_explorer(tmp_path: Path) -> None:
    notes = tmp_path / "my notes & ideas.txt"
    notes.write_text("x")
    notepad = resolve_app("notepad", {})
    explorer = resolve_app("file explorer", {})
    assert notepad is not None and explorer is not None
    assert launch_spec(notepad, notes, lambda: None) == ("notepad.exe", f'"{notes}"')
    assert launch_spec(explorer, notes, lambda: None) == ("explorer.exe", f'/select,"{notes}"')
    assert launch_spec(explorer, tmp_path, lambda: None) == ("explorer.exe", f'"{tmp_path}"')
    assert launch_spec(notepad, None, lambda: None) == ("notepad.exe", "")


def test_launch_spec_uses_code_exe_never_code_cmd(tmp_path: Path) -> None:
    vscode = resolve_app("vs code", {})
    assert vscode is not None
    code = Path("/apps/Microsoft VS Code/Code.exe")
    assert launch_spec(vscode, tmp_path, lambda: code) == (str(code), f'"{tmp_path}"')
    with pytest.raises(LookupError, match="VS Code"):
        launch_spec(vscode, None, lambda: None)


def test_launch_spec_terminal_opens_a_folder(tmp_path: Path) -> None:
    terminal = resolve_app("terminal", {})
    assert terminal is not None
    assert launch_spec(terminal, tmp_path, lambda: None) == ("wt.exe", f'-d "{tmp_path}"')
    (tmp_path / "x.txt").write_text("x")
    with pytest.raises(ValueError, match="folders"):
        launch_spec(terminal, tmp_path / "x.txt", lambda: None)
    settings = resolve_app("settings", {})
    assert settings is not None
    with pytest.raises(ValueError):
        launch_spec(settings, tmp_path, lambda: None)


def test_find_vscode_user_system_and_code_cmd_neighbour() -> None:
    user = Path("/u/AppData/Local/Programs/Microsoft VS Code/Code.exe")
    system = Path("/pf/Microsoft VS Code/Code.exe")
    custom = Path("/tools/VSCode/Code.exe")

    def env(**extra: str) -> dict[str, str]:
        return {"LOCALAPPDATA": "/u/AppData/Local", "ProgramFiles": "/pf", **extra}

    assert find_vscode(env(), lambda p: p == user, lambda _: None) == user
    assert find_vscode(env(), lambda p: p == system, lambda _: None) == system
    assert find_vscode(env(), lambda p: p == custom, lambda _: "/tools/VSCode/bin/code.cmd") == custom
    assert find_vscode(env(), lambda p: False, lambda _: None) is None


def test_pick_window_prefers_exact_then_hint_then_substring() -> None:
    windows_list = [(1, "notes.txt - Notepad"), (2, "main.py - Mark_OS - Visual Studio Code"),
                    (3, "Downloads"), (4, "Inbox - Outlook"), (5, "Report - Microsoft\u200b Edge")]
    assert pick_window(windows_list, "downloads", None) == (3, "Downloads")
    assert pick_window(windows_list, "vs code", "Visual Studio Code") == (2, windows_list[1][1])
    assert pick_window(windows_list, "inbox", None) == (4, "Inbox - Outlook")
    assert pick_window(windows_list, "edge", "Microsoft Edge") == (5, windows_list[4][1])
    assert pick_window(windows_list, "spotify", None) is None
    assert pick_window([(9, "")], "", None) is None


def test_protected_images_include_the_shell_and_security() -> None:
    assert {"explorer.exe", "msmpeng.exe", "lsass.exe", "python.exe"} <= PROTECTED_IMAGES


class Recorder:
    def __init__(self) -> None:
        self.calls: list[tuple[Any, ...]] = []

    def startfile(self, *args: Any) -> None:
        self.calls.append(args)


def test_windows_open_app_goes_through_shell_execute(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rec = Recorder()
    monkeypatch.setattr(os, "startfile", rec.startfile, raising=False)
    notes = tmp_path / "Q3 & Q4 நோட்ஸ்.txt"
    notes.write_text("x")
    message = WindowsPlatform().open_app("notepad", notes, {})
    assert rec.calls == [("notepad.exe", "open", f'"{notes}"')]
    assert message == f"Opened Notepad with {notes.name}"
    with pytest.raises(LookupError, match="photoshop"):
        WindowsPlatform().open_app("photoshop", None, {})


def test_windows_close_app_is_graceful(monkeypatch: pytest.MonkeyPatch) -> None:
    ran: list[list[str]] = []

    def fake_run(argv: list[str], **_: Any) -> subprocess.CompletedProcess[bytes]:
        ran.append(argv)
        return subprocess.CompletedProcess(argv, 0, b"", b"")

    monkeypatch.setattr(windows.subprocess, "run", fake_run)
    monkeypatch.setattr(windows, "_running_images", lambda: {"code.exe"})
    assert "VS Code" in WindowsPlatform().close_app("vs code", {})
    assert ran == [["taskkill", "/IM", "Code.exe"]] and "/F" not in ran[0]

    assert "isn't running" in WindowsPlatform().close_app("notepad", {})
    with pytest.raises(PermissionError):
        WindowsPlatform().close_app("file explorer", {})
    assert len(ran) == 1


def test_app_entry_is_frozen() -> None:
    entry = AppEntry("x", "X", "exe", "x.exe", "x.exe", None)
    with pytest.raises(AttributeError):
        entry.key = "y"  # type: ignore[misc]
