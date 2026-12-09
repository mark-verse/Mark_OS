"""Windows implementation of the platform layer."""

from __future__ import annotations

import os
from pathlib import Path

from jarvis.platform.base import Platform


class WindowsPlatform(Platform):
    name = "windows"

    def open_path(self, path: Path) -> None:
        os.startfile(str(path))  # type: ignore[attr-defined]  # Windows-only API

    def shell_argv(self, command: str) -> list[str]:
        # PowerShell without profile or interactive prompts; commands are policy-checked first.
        return ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command]
