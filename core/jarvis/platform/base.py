"""Platform interface used by tools. Keeps OS-specific code out of tool logic."""

from __future__ import annotations

import subprocess
import sys
import webbrowser
from abc import ABC, abstractmethod
from pathlib import Path


class Platform(ABC):
    name: str = "generic"

    @abstractmethod
    def open_path(self, path: Path) -> None: ...

    def open_url(self, url: str) -> None:
        webbrowser.open(url)

    @abstractmethod
    def shell_argv(self, command: str) -> list[str]:
        """argv used to run an already policy-checked command without shell=True."""

    def read_clipboard(self) -> str:
        raise NotImplementedError("clipboard is not supported on this platform yet")

    def write_clipboard(self, text: str) -> None:
        raise NotImplementedError("clipboard is not supported on this platform yet")


class GenericPlatform(Platform):
    name = sys.platform

    def open_path(self, path: Path) -> None:
        opener = "open" if sys.platform == "darwin" else "xdg-open"
        subprocess.Popen([opener, str(path)])

    def shell_argv(self, command: str) -> list[str]:
        return ["/bin/sh", "-c", command]
