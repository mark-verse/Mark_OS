"""File tools (first slice): list_dir (Tier 0) and move (Tier 1, undoable).

Paths are checked by the policy engine's path guard before these functions ever run.
"""

from __future__ import annotations

import asyncio
import shutil
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from jarvis.safety.tiers import RiskTier
from jarvis.tools.registry import ToolRegistry, ToolResult, ToolSpec


class ListDirInput(BaseModel):
    path: str = Field(description="Absolute folder path inside your allowed folders")


class MoveInput(BaseModel):
    source: str = Field(description="Absolute path of the file or folder to move")
    destination: str = Field(description="Absolute destination path (a folder or a new full path)")


async def list_dir(args: ListDirInput) -> ToolResult:
    def _list() -> list[dict[str, Any]]:
        entries = []
        for child in sorted(Path(args.path).iterdir(), key=lambda p: p.name.lower())[:500]:
            entries.append({"name": child.name, "is_dir": child.is_dir(),
                            "size": child.stat().st_size if child.is_file() else None})
        return entries

    entries = await asyncio.to_thread(_list)
    names = ", ".join(e["name"] + ("/" if e["is_dir"] else "") for e in entries[:50])
    return ToolResult(summary=f"{len(entries)} entries: {names}", data=entries, untrusted=True)


async def move(args: MoveInput) -> ToolResult:
    source, destination = Path(args.source), Path(args.destination)
    if not source.exists():
        raise FileNotFoundError(f"{source} does not exist")
    target = destination / source.name if destination.is_dir() else destination
    if target.exists():
        raise FileExistsError(f"{target} already exists; refusing to overwrite")
    target.parent.mkdir(parents=True, exist_ok=True)
    await asyncio.to_thread(shutil.move, str(source), str(target))
    return ToolResult(summary=f"Moved {source.name} to {target.parent}",
                      inverse={"from": str(target), "to": str(source)})


async def undo_move(inverse: dict[str, Any]) -> str:
    current, original = Path(inverse["from"]), Path(inverse["to"])
    if original.exists():
        raise FileExistsError(f"cannot undo: {original} exists again")
    original.parent.mkdir(parents=True, exist_ok=True)
    await asyncio.to_thread(shutil.move, str(current), str(original))
    return f"Moved {original.name} back to {original.parent}"


def register_file_tools(registry: ToolRegistry) -> None:
    registry.register(ToolSpec("list_dir", "List the contents of a folder.", ListDirInput, list_dir,
                               RiskTier.READ_ONLY, timeout_s=15))
    registry.register(ToolSpec("move", "Move a file or folder (undoable).", MoveInput, move,
                               RiskTier.REVERSIBLE, reversible=True, undo_handler=undo_move,
                               timeout_s=60))
