"""App tools (Tier 1, logged, not undoable): open_file and open_url via the platform layer.

Opening executables or scripts is raised to Tier 2 by the policy engine (it runs code).
"""

from __future__ import annotations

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


async def open_file(args: OpenFileInput) -> ToolResult:
    path = Path(args.path)
    if not path.exists():
        raise FileNotFoundError(f"{path} does not exist")
    get_platform().open_path(path)
    return ToolResult(summary=f"Opened {path.name}")


async def open_url(args: OpenUrlInput) -> ToolResult:
    get_platform().open_url(args.url)
    return ToolResult(summary=f"Opened {args.url} in the browser")


def register_app_tools(registry: ToolRegistry) -> None:
    registry.register(ToolSpec("open_file", "Open a file with its default app.", OpenFileInput, open_file,
                               RiskTier.REVERSIBLE, timeout_s=10))
    registry.register(ToolSpec("open_url", "Open a web page in the default browser.", OpenUrlInput,
                               open_url, RiskTier.REVERSIBLE, timeout_s=10))
