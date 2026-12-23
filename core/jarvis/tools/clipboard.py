"""Clipboard tools: read_clipboard (Tier 0, untrusted output) and write_clipboard (Tier 1, undoable)."""

from __future__ import annotations

import asyncio
from typing import Any

from pydantic import BaseModel, Field

from jarvis.platform import get_platform
from jarvis.safety.tiers import RiskTier
from jarvis.tools.registry import ToolRegistry, ToolResult, ToolSpec

MAX_CLIPBOARD_CHARS = 50_000


class NoInput(BaseModel):
    pass


class WriteClipboardInput(BaseModel):
    text: str = Field(description="Text to place on the clipboard", max_length=MAX_CLIPBOARD_CHARS)


async def read_clipboard(_: NoInput) -> ToolResult:
    text = await asyncio.to_thread(get_platform().read_clipboard)
    return ToolResult(summary=text[:MAX_CLIPBOARD_CHARS], untrusted=True)


async def write_clipboard(args: WriteClipboardInput) -> ToolResult:
    platform = get_platform()
    try:
        previous = await asyncio.to_thread(platform.read_clipboard)
    except Exception:
        previous = ""
    await asyncio.to_thread(platform.write_clipboard, args.text)
    return ToolResult(summary=f"Copied {len(args.text)} characters to the clipboard.",
                      inverse={"previous": previous[:MAX_CLIPBOARD_CHARS]})


async def undo_write_clipboard(inverse: dict[str, Any]) -> str:
    await asyncio.to_thread(get_platform().write_clipboard, str(inverse.get("previous", "")))
    return "Restored the previous clipboard contents."


def register_clipboard_tools(registry: ToolRegistry) -> None:
    registry.register(ToolSpec("read_clipboard", "Read text from the clipboard.", NoInput, read_clipboard,
                               RiskTier.READ_ONLY, timeout_s=10, private_data="clipboard"))
    registry.register(ToolSpec("write_clipboard", "Put text on the clipboard (undoable).",
                               WriteClipboardInput, write_clipboard, RiskTier.REVERSIBLE, reversible=True,
                               undo_handler=undo_write_clipboard, timeout_s=10))
