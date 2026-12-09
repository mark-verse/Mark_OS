"""Windows implementation of the platform layer."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from jarvis.platform.base import Platform


class WindowsPlatform(Platform):
    name = "windows"

    def open_path(self, path: Path) -> None:
        os.startfile(str(path))  # type: ignore[attr-defined]  # Windows-only API

    def shell_argv(self, command: str) -> list[str]:
        # PowerShell without profile or interactive prompts; commands are policy-checked first.
        return ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command]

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
