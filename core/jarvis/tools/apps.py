"""App tools via the platform layer: open_file, open_url, open_app and focus_window (Tier 1, logged,
not undoable) and close_app (Tier 2: it asks first, and closes gracefully so apps can ask to save).

Opening executables or scripts is raised to Tier 2 by the policy engine (it runs code).
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from pathlib import Path
from urllib.parse import urlparse

from pydantic import BaseModel, Field, field_validator

from jarvis.platform import get_platform
from jarvis.safety.tiers import RiskTier
from jarvis.tools.registry import ToolRegistry, ToolResult, ToolSpec


class OpenFileInput(BaseModel):
    path: str = Field(description="Absolute path of the file to open with its default app")


class OpenUrlInput(BaseModel):
    url: str = Field(description="An http(s) URL to open in the default browser")

    @field_validator("url")
    @classmethod
    def _http_only(cls, value: str) -> str:
        if urlparse(value).scheme not in {"http", "https"}:
            raise ValueError("only http and https URLs can be opened")
        return value


class OpenAppInput(BaseModel):
    app: str = Field(description="App name, e.g. 'VS Code', 'Notepad', 'File Explorer', 'Settings', "
                     "'Chrome', 'Terminal'")
    path: str | None = Field(None, description="Optional absolute path of a file or folder to open in it")


class FocusWindowInput(BaseModel):
    query: str = Field(description="App name or words from the window's title")


class CloseAppInput(BaseModel):
    app: str = Field(description="App name to close the way its close button would (it may ask to save)")


async def open_file(args: OpenFileInput) -> ToolResult:
    path = Path(args.path)
    if not path.exists():
        raise FileNotFoundError(f"{path} does not exist")
    get_platform().open_path(path)
    return ToolResult(summary=f"Opened {path.name}")


async def open_url(args: OpenUrlInput) -> ToolResult:
    get_platform().open_url(args.url)
    return ToolResult(summary=f"Opened {args.url} in the browser")


def register_app_tools(registry: ToolRegistry, extra_apps: Mapping[str, str] | None = None) -> None:
    extra = dict(extra_apps or {})

    async def open_app(args: OpenAppInput) -> ToolResult:
        path = Path(args.path) if args.path else None
        if path is not None and not path.exists():
            raise FileNotFoundError(f"{path} does not exist")
        return ToolResult(summary=await asyncio.to_thread(get_platform().open_app, args.app, path, extra))

    async def focus_window(args: FocusWindowInput) -> ToolResult:
        return ToolResult(summary=await asyncio.to_thread(get_platform().focus_window, args.query, extra))

    async def close_app(args: CloseAppInput) -> ToolResult:
        return ToolResult(summary=await asyncio.to_thread(get_platform().close_app, args.app, extra))

    registry.register(ToolSpec("open_file", "Open a file with its default app.", OpenFileInput, open_file,
                               RiskTier.REVERSIBLE, timeout_s=10))
    registry.register(ToolSpec("open_url", "Open a web page in the default browser.", OpenUrlInput,
                               open_url, RiskTier.REVERSIBLE, timeout_s=10))
    registry.register(ToolSpec("open_app", "Start an app by name, optionally with a file or folder in it "
                               "(e.g. a project folder in VS Code). Windows.", OpenAppInput, open_app,
                               RiskTier.REVERSIBLE, timeout_s=15))
    registry.register(ToolSpec("focus_window", "Bring an open app's window to the front. Windows.",
                               FocusWindowInput, focus_window, RiskTier.REVERSIBLE, timeout_s=10))
    registry.register(ToolSpec("close_app", "Close an app gracefully (it may ask to save first). Windows.",
                               CloseAppInput, close_app, RiskTier.CONSEQUENTIAL, timeout_s=20))
