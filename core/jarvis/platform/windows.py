"""Windows implementation of the platform layer."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import psutil

from jarvis.platform.base import Platform
from jarvis.platform.windows_apps import (
    PROTECTED_IMAGES,
    find_vscode,
    known_apps,
    launch_spec,
    pick_window,
    resolve_app,
)


class WindowsPlatform(Platform):
    name = "windows"

    def open_path(self, path: Path) -> None:
        os.startfile(str(path))  # type: ignore[attr-defined]  # Windows-only API

    def shell_argv(self, command: str, keep_open: bool = False) -> list[str]:
        # PowerShell without a profile; commands are policy-checked first. Foreground runs allow no
        # prompts. A background run's window stays open after the command ends, so errors stay readable.
        if keep_open:
            return ["powershell.exe", "-NoProfile", "-NoExit", "-Command", command]
        return ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command]

    def start_background(self, argv: list[str], cwd: str | None, env: dict[str, str]) -> int:
        proc = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                creationflags=_NEW_CONSOLE | _NEW_PROCESS_GROUP)
        return proc.pid

    def read_clipboard(self) -> str:
        script = "[Console]::OutputEncoding = [Text.Encoding]::UTF8; Get-Clipboard -Raw"
        done = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                              capture_output=True, timeout=10, check=True)
        return done.stdout.decode("utf-8", errors="replace").rstrip("\r\n")

    def write_clipboard(self, text: str) -> None:
        # Text goes through stdin, never into the command line, so it cannot inject PowerShell.
        script = ("[Console]::InputEncoding = [Text.Encoding]::UTF8; "
                  "Set-Clipboard -Value ([Console]::In.ReadToEnd())")
        subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                       input=text.encode("utf-8"), capture_output=True, timeout=10, check=True)

    # -- apps (ShellExecute, never cmd.exe) -----------------------------------------------------------

    def open_app(self, name: str, path: Path | None, extra: Mapping[str, str]) -> str:
        entry = resolve_app(name, extra)
        if entry is None:
            raise LookupError(f"I don't know an app called {name}. I can open {known_apps()}, "
                              "or apps you add in Settings")
        target, arguments = launch_spec(entry, path,
                                        lambda: find_vscode(os.environ, Path.is_file, shutil.which))
        try:
            os.startfile(target, "open", arguments)  # type: ignore[attr-defined]  # Windows-only API
        except FileNotFoundError:
            raise FileNotFoundError(f"{entry.label} doesn't seem to be installed") from None
        return f"Opened {entry.label}" + (f" with {path.name}" if path is not None else "")

    def focus_window(self, query: str, extra: Mapping[str, str]) -> str:
        entry = resolve_app(query, extra)
        user32 = _user32()
        match = pick_window(_visible_windows(user32), query, entry.title_hint if entry else None)
        if match is None:
            raise LookupError(f"I can't see an open window for {query}")
        hwnd, title = match
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, _SW_RESTORE)
        if user32.SetForegroundWindow(hwnd):
            return f"Switched to {title}"
        _flash(user32, hwnd)  # Windows refuses focus changes from background apps in some cases
        return f"Windows didn't let me switch to {title}, so I made it flash in the taskbar"

    def close_app(self, name: str, extra: Mapping[str, str]) -> str:
        entry = resolve_app(name, extra)
        bare_exe = name.strip().lower().endswith(".exe") and not any(c in name for c in "\\/:")
        image = entry.image if entry is not None else name.strip() if bare_exe else None
        label = entry.label if entry is not None else name.strip()
        if image is None:
            raise LookupError(f"I don't know an app called {name}")
        if image.lower() in PROTECTED_IMAGES:
            raise PermissionError(f"I won't close {label}: Windows or JARVIS needs it running")
        if image.lower() not in _running_images():
            return f"{label} isn't running"
        # No /F: taskkill asks the app to close like its close button, so it can ask to save first.
        done = subprocess.run(["taskkill", "/IM", image], capture_output=True, timeout=15,
                              creationflags=_NO_WINDOW)
        if done.returncode != 0:
            raise RuntimeError(f"{label} didn't accept the request to close (it may be busy, or it has "
                               "no window). Close it yourself if it's stuck")
        return f"Asked {label} to close. If it has unsaved work, it will ask you first"


_SW_RESTORE = 9
_NEW_CONSOLE = 0x00000010  # CREATE_NEW_CONSOLE: its own window
_NEW_PROCESS_GROUP = 0x00000200  # CREATE_NEW_PROCESS_GROUP: Ctrl+C in JARVIS's console doesn't reach it
_NO_WINDOW = 0x08000000  # CREATE_NO_WINDOW: no console flash when a helper runs


def _running_images() -> set[str]:
    return {(p.info.get("name") or "").lower() for p in psutil.process_iter(["name"])}


def _user32() -> Any:
    """user32.dll with the argument types this module uses (window handles are pointer-sized)."""
    if sys.platform != "win32":  # Win32 only; this check also lets type checkers skip it elsewhere
        raise NotImplementedError("Win32 windows are only available on Windows")
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    hwnd = wintypes.HWND
    for name, args in {"IsWindowVisible": [hwnd], "GetWindowTextLengthW": [hwnd], "IsIconic": [hwnd],
                       "GetWindowTextW": [hwnd, wintypes.LPWSTR, ctypes.c_int], "SetForegroundWindow": [hwnd],
                       "ShowWindow": [hwnd, ctypes.c_int]}.items():
        getattr(user32, name).argtypes = args
    return user32


def _visible_windows(user32: Any) -> list[tuple[int, str]]:
    """Visible, titled, not-cloaked top-level windows, most recently used first."""
    if sys.platform != "win32":
        raise NotImplementedError("Win32 windows are only available on Windows")
    import ctypes
    from ctypes import wintypes

    dwmapi = ctypes.WinDLL("dwmapi")
    dwmapi.DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
    found: list[tuple[int, str]] = []
    cloaked = wintypes.DWORD()

    def collect(hwnd: int, _: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length == 0:
            return True
        cloaked.value = 0
        dwmapi.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(cloaked), ctypes.sizeof(cloaked))  # CLOAKED
        if cloaked.value:  # suspended store apps keep invisible windows that report as visible
            return True
        buffer = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buffer, length + 1)
        if buffer.value != "Program Manager":  # the desktop itself
            found.append((hwnd, buffer.value))
        return True

    callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)(collect)
    user32.EnumWindows(callback, 0)
    return found


def _flash(user32: Any, hwnd: int) -> None:
    """Flash the window's taskbar button until the owner clicks it."""
    if sys.platform != "win32":
        raise NotImplementedError("Win32 windows are only available on Windows")
    import ctypes
    from ctypes import wintypes

    class FlashInfo(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.UINT), ("hwnd", wintypes.HWND), ("dwFlags", wintypes.DWORD),
                    ("uCount", wintypes.UINT), ("dwTimeout", wintypes.DWORD)]

    info = FlashInfo(ctypes.sizeof(FlashInfo), hwnd, 3 | 12, 0, 0)  # FLASHW_ALL | FLASHW_TIMERNOFG
    user32.FlashWindowEx(ctypes.byref(info))
