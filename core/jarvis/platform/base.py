"""Platform interface used by tools. Keeps OS-specific code out of tool logic."""

from __future__ import annotations

import subprocess
import sys
import webbrowser
from abc import ABC, abstractmethod
from collections.abc import Mapping
from pathlib import Path


class Platform(ABC):
    name: str = "generic"

    @abstractmethod
    def open_path(self, path: Path) -> None: ...

    def open_url(self, url: str) -> None:
        webbrowser.open(url)

    @abstractmethod
    def shell_argv(self, command: str, keep_open: bool = False) -> list[str]:
        """argv used to run an already policy-checked command without shell=True. keep_open: the
        command runs in its own window, which stays open after it ends so its output can be read."""

    @abstractmethod
    def start_background(self, argv: list[str], cwd: str | None, env: dict[str, str]) -> int:
        """Start argv detached from JARVIS (in its own window on Windows). Returns the process id."""

    def read_clipboard(self) -> str:
        raise NotImplementedError("clipboard is not supported on this platform yet")

    def write_clipboard(self, text: str) -> None:
        raise NotImplementedError("clipboard is not supported on this platform yet")

    def open_app(self, name: str, path: Path | None, extra: Mapping[str, str]) -> str:
        """Start an app by name, optionally with a file or folder. Returns what to tell the owner."""
        raise NotImplementedError(_WINDOWS_ONLY)

    def focus_window(self, query: str, extra: Mapping[str, str]) -> str:
        """Bring an open window to the front (by app name or title words)."""
        raise NotImplementedError(_WINDOWS_ONLY)

    def close_app(self, name: str, extra: Mapping[str, str]) -> str:
        """Ask an app to close the way its close button would (it may ask to save)."""
        raise NotImplementedError(_WINDOWS_ONLY)

    # -- alerts (reminders) ------------------------------------------------------------------------------

    def show_notification(self, title: str, body: str) -> bool:
        """Show a system notification. Returns False where that is not available."""
        return False

    def speak(self, text: str, fallback: str) -> subprocess.Popen[bytes] | None:
        """Start saying text aloud (fallback when no voice can say it). Returns the speech process to stop
        it with, or None where speech is not available."""
        return None


_WINDOWS_ONLY = "Opening, switching to and closing apps works on Windows only for now."


class GenericPlatform(Platform):
    name = sys.platform

    def open_path(self, path: Path) -> None:
        opener = "open" if sys.platform == "darwin" else "xdg-open"
        subprocess.Popen([opener, str(path)])

    def shell_argv(self, command: str, keep_open: bool = False) -> list[str]:
        return ["/bin/sh", "-c", command]

    def start_background(self, argv: list[str], cwd: str | None, env: dict[str, str]) -> int:
        proc = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, start_new_session=True)
        return proc.pid
