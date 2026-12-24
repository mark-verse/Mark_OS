"""File-writing tools: create_file, edit_file, rename and copy, all undoable.

Text tools work on UTF-8 text files up to 1 MB with no NUL bytes; a file with Windows line endings
keeps them. Undo never overwrites the owner's own later changes: each undo entry carries a fingerprint
of what JARVIS left behind, and undo refuses when the file no longer matches. Undo of a created or
copied item sends it to the Recycle Bin; nothing here deletes permanently.
Paths are checked by the policy engine's path guard before these functions run.
"""

from __future__ import annotations

import asyncio
import codecs
import difflib
import hashlib
import os
import shutil
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, field_validator, model_validator
from send2trash import send2trash

from jarvis.config import data_dir
from jarvis.safety.tiers import RiskTier
from jarvis.tools.registry import ToolRegistry, ToolResult, ToolSpec

MAX_TEXT_BYTES = 1_000_000
MAX_COPY_BYTES = 2 * 1024**3  # copies need no card, so they stay small enough not to fill a disk
MAX_COPY_ENTRIES = 10_000
MAX_PREVIEW_LINES = 80
_BAD_NAME_CHARS = frozenset('<>:"/\\|?*') | frozenset(chr(c) for c in range(32))
_RESERVED_NAMES = frozenset({"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)),
                             *(f"lpt{i}" for i in range(1, 10))})


# -- inputs --------------------------------------------------------------------------------------------


class CreateFileInput(BaseModel):
    path: str = Field(description="Absolute path of the new file (its folder must exist)")
    content: str = Field(description="The file's text (UTF-8)")


class EditFileInput(BaseModel):
    path: str = Field(description="Absolute path of an existing text file")
    find: str | None = Field(None, description="Exact text to replace (must appear once unless replace_all)")
    replace: str | None = Field(None, description="Text to put in its place")
    replace_all: bool = Field(False, description="Replace every match of find")
    content: str | None = Field(None, description="The whole new text (instead of find and replace)")

    @model_validator(mode="after")
    def _one_way(self) -> EditFileInput:
        find_replace = bool(self.find) and self.replace is not None
        if find_replace == (self.content is not None) or (self.content is not None and (
                self.find is not None or self.replace is not None)):
            raise ValueError("give find and replace, or content, but not both")
        return self


class RenameInput(BaseModel):
    path: str = Field(description="Absolute path of the file or folder to rename")
    new_name: str = Field(description="The new name only (same folder), e.g. 'Report final.docx'")

    @field_validator("new_name")
    @classmethod
    def _bare_name(cls, value: str) -> str:
        problem = _name_problem(value)
        if problem:
            raise ValueError(problem)
        return value


class CopyInput(BaseModel):
    source: str = Field(description="Absolute path of the file or folder to copy")
    destination: str = Field(description="An existing folder to copy into, or the copy's new full path")


def _name_problem(name: str) -> str | None:
    if not name.strip() or name in {".", ".."}:
        return "the new name is empty"
    if any(ch in _BAD_NAME_CHARS for ch in name):
        return 'a name cannot contain any of \\ / : * ? " < > | (give just the new name, not a path)'
    if name.endswith((".", " ")):
        return "a name cannot end with a dot or a space on Windows"
    if name.split(".")[0].strip().lower() in _RESERVED_NAMES:
        return f"{name} is a reserved name on Windows"
    if len(name) > 255:
        return "the new name is too long"
    return None


# -- helpers -------------------------------------------------------------------------------------------


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _is_link(path: Path) -> bool:
    return path.is_symlink() or os.path.isjunction(path)


def _tree_fingerprint(path: Path) -> str:
    """Names, sizes and modified times of everything under `path` (or of the file itself)."""
    digest = hashlib.sha256()
    items = [path] if path.is_file() else sorted(path.rglob("*"))
    for item in items:
        stat = item.lstat()
        rel = item.name if item == path else item.relative_to(path).as_posix()
        digest.update(f"{rel}\0{item.is_dir()}\0{stat.st_size}\0{stat.st_mtime_ns}\n".encode())
    return digest.hexdigest()


def _read_text_file(path: Path) -> tuple[bytes, str, bool]:
    """(raw bytes, text without a BOM, had a BOM). Refuses folders, large files and binary files."""
    if not path.is_file():
        raise FileNotFoundError(f"{path} is not an existing file")
    if path.stat().st_size > MAX_TEXT_BYTES:
        raise ValueError(f"{path.name} is over 1 MB; I only edit text files up to 1 MB")
    raw = path.read_bytes()
    not_text = ValueError(f"{path.name} looks like a binary file or isn't UTF-8 text; "
                          "I only edit UTF-8 text files")
    if b"\x00" in raw:
        raise not_text
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise not_text from None
    return raw, text, raw.startswith(codecs.BOM_UTF8)


def _check_new_text(text: str) -> bytes:
    data = text.encode("utf-8")
    if b"\x00" in data:
        raise ValueError("the text contains a NUL character, which text files cannot hold")
    if len(data) > MAX_TEXT_BYTES:
        raise ValueError("the text is over 1 MB; I only write text files up to 1 MB")
    return data


def _gone_message(path: Path) -> str:
    return f"{path.name} was already gone"


def _changed(path: Path, since: str) -> RuntimeError:
    return RuntimeError(f"{path.name} has changed since I {since} it, so I left it alone")


# -- create_file ---------------------------------------------------------------------------------------


async def create_file(args: CreateFileInput) -> ToolResult:
    target = Path(args.path)
    data = _check_new_text(args.content)
    if not target.parent.is_dir():
        raise FileNotFoundError(f"the folder {target.parent} does not exist")
    try:
        with target.open("xb") as handle:  # "x": never overwrite, even if the file appears meanwhile
            handle.write(data)
    except FileExistsError:
        raise FileExistsError(f"{target} already exists; I won't overwrite it") from None
    return ToolResult(summary=f"Created {target}", inverse={"path": str(target), "sha256": _sha256(data)})


async def undo_create_file(inverse: dict[str, Any]) -> str:
    target = Path(inverse["path"])
    if not target.exists():
        return _gone_message(target)
    if not target.is_file() or _file_sha256(target) != inverse["sha256"]:
        raise _changed(target, "created")
    await asyncio.to_thread(send2trash, str(target))
    return f"Moved {target.name} to the Recycle Bin"


# -- edit_file -----------------------------------------------------------------------------------------


@dataclass(frozen=True)
class _EditPlan:
    path: Path
    old_text: str  # with "\n" line breaks, for the diff
    new_text: str
    new_bytes: bytes
    original: bytes
    summary: str


def _plan_edit(args: EditFileInput) -> _EditPlan:
    path = Path(args.path)
    original, text, bom = _read_text_file(path)
    crlf = "\r\n" in text and text.count("\r\n") == text.count("\n")  # only when every break is CRLF

    def lf(value: str) -> str:
        return value.replace("\r\n", "\n") if crlf else value

    old = lf(text)
    if args.content is not None:
        new, summary = lf(args.content), f"Rewrote {path.name}"
    else:
        find, replace = lf(args.find or ""), lf(args.replace or "")
        count = old.count(find)
        if count == 0:
            raise ValueError(f"the text to find is not in the file {path.name}")
        if count > 1 and not args.replace_all:
            raise ValueError(f"the text to find appears {count} times in {path.name}; include more "
                             "surrounding text, or set replace_all")
        new = old.replace(find, replace) if args.replace_all else old.replace(find, replace, 1)
        summary = f"Edited {path.name} ({count} {'change' if count == 1 else 'changes'})"
    data = _check_new_text(new.replace("\n", "\r\n") if crlf else new)
    if bom:
        data = codecs.BOM_UTF8 + data
    return _EditPlan(path, old, new, data, original, summary)


async def edit_file(args: EditFileInput) -> ToolResult:
    plan = _plan_edit(args)
    if plan.new_bytes == plan.original:
        return ToolResult(summary=f"{plan.path.name} already says that; nothing changed")
    backups = data_dir() / "undo_backups"
    backups.mkdir(parents=True, exist_ok=True)
    backup = backups / f"{uuid.uuid4().hex}.bak"
    backup.write_bytes(plan.original)
    try:
        plan.path.write_bytes(plan.new_bytes)
    except OSError as exc:
        # A write that fails partway (a full disk) can leave the file cut short: put the original back,
        # and keep the saved copy if that fails too.
        if not _put_back(plan.path, plan.original):
            raise OSError(f"I couldn't save the change to {plan.path.name} ({exc.strerror or exc}) and "
                          f"couldn't check that the original is intact. A copy of the original is saved "
                          f"at {backup}") from exc
        backup.unlink(missing_ok=True)
        raise
    return ToolResult(summary=plan.summary, inverse={"path": str(plan.path), "backup": str(backup),
                                                     "sha256": _sha256(plan.new_bytes)})


def _put_back(path: Path, original: bytes) -> bool:
    """After a failed write: True once the file holds its original bytes again (or never lost them)."""
    try:
        if path.read_bytes() != original:
            path.write_bytes(original)
        return True
    except OSError:
        return False


async def undo_edit_file(inverse: dict[str, Any]) -> str:
    target, backup = Path(inverse["path"]), Path(inverse["backup"])
    if not backup.is_file():
        raise FileNotFoundError(f"the saved copy of {target.name} is missing, so I can't restore it")
    if not target.is_file() or _file_sha256(target) != inverse["sha256"]:
        raise _changed(target, "edited")
    target.write_bytes(backup.read_bytes())
    backup.unlink()
    return f"Restored {target.name} to how it was before my edit"


async def preview_edit_file(args: EditFileInput) -> str | None:
    try:
        plan = _plan_edit(args)
    except (OSError, ValueError) as exc:
        return f"This edit can't be applied: {exc}"
    lines = list(difflib.unified_diff(plan.old_text.splitlines(), plan.new_text.splitlines(),
                                      f"{plan.path.name} (now)", f"{plan.path.name} (after)",
                                      lineterm=""))
    if not lines:
        return "No change: the file already says that."
    if len(lines) > MAX_PREVIEW_LINES:
        lines = lines[:MAX_PREVIEW_LINES] + [f"... {len(lines) - MAX_PREVIEW_LINES} more lines"]
    return "\n".join(lines)


# -- rename --------------------------------------------------------------------------------------------


def _same_item(a: Path, b: Path) -> bool:
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


async def rename(args: RenameInput) -> ToolResult:
    source = Path(args.path)
    if not source.exists():
        raise FileNotFoundError(f"{source} does not exist")
    target = source.with_name(args.new_name)
    if target.name == source.name:
        raise ValueError(f"{source.name} already has that name")
    if target.exists() and not _same_item(source, target):  # a case-only rename is the same item
        raise FileExistsError(f"{target.name} already exists in that folder; I won't overwrite it")
    source.rename(target)
    return ToolResult(summary=f"Renamed {source.name} to {target.name}",
                      inverse={"from": str(target), "to": str(source)})


async def undo_rename(inverse: dict[str, Any]) -> str:
    current, original = Path(inverse["from"]), Path(inverse["to"])
    if not current.exists():
        raise FileNotFoundError(f"{current.name} is no longer there, so I can't rename it back")
    if original.exists() and not _same_item(current, original):
        raise FileExistsError(f"{original.name} exists again, so I can't rename {current.name} back")
    current.rename(original)
    return f"Renamed {current.name} back to {original.name}"


# -- copy ----------------------------------------------------------------------------------------------


def _check_copyable(source: Path) -> None:
    """Folders with links are refused: copying would pull in whatever the links point at."""
    if source.is_file():
        if source.stat().st_size > MAX_COPY_BYTES:
            raise ValueError(f"{source.name} is over 2 GB; copy it in Explorer instead")
        return
    total, entries = 0, 0
    for root, dirs, files in os.walk(source, followlinks=False):
        for name in dirs + files:
            if _is_link(Path(root, name)):
                raise ValueError(f"{source.name} contains a link to another place ({name}); "
                                 "I don't copy folders with links")
        entries += len(dirs) + len(files)
        total += sum(Path(root, name).stat().st_size for name in files)
        if entries > MAX_COPY_ENTRIES or total > MAX_COPY_BYTES:
            raise ValueError(f"{source.name} is too big to copy without asking (over "
                             f"{MAX_COPY_ENTRIES:,} items or 2 GB); copy it in Explorer instead")


async def copy(args: CopyInput) -> ToolResult:
    source, destination = Path(args.source), Path(args.destination)
    if not source.exists():
        raise FileNotFoundError(f"{source} does not exist")
    target = destination / source.name if destination.is_dir() else destination
    if target.exists():
        raise FileExistsError(f"{target} already exists; I won't overwrite it")
    if source.is_dir() and target.resolve().is_relative_to(source.resolve()):
        raise ValueError(f"I can't copy {source.name} into itself")
    if not target.parent.is_dir():
        raise FileNotFoundError(f"the folder {target.parent} does not exist")

    def _copy() -> str:
        _check_copyable(source)
        if source.is_dir():
            shutil.copytree(source, target)
        else:
            shutil.copy2(source, target)
        return _tree_fingerprint(target)

    fingerprint = await asyncio.to_thread(_copy)
    return ToolResult(summary=f"Copied {source.name} to {target}",
                      inverse={"path": str(target), "fingerprint": fingerprint})


async def undo_copy(inverse: dict[str, Any]) -> str:
    target = Path(inverse["path"])
    if not target.exists():
        return _gone_message(target)
    if await asyncio.to_thread(_tree_fingerprint, target) != inverse["fingerprint"]:
        raise _changed(target, "copied")
    await asyncio.to_thread(send2trash, str(target))
    return f"Moved {target.name} to the Recycle Bin"


def register_write_tools(registry: ToolRegistry) -> None:
    registry.register(ToolSpec(
        "create_file", "Create a new text file (never overwrites; undoable).", CreateFileInput, create_file,
        RiskTier.REVERSIBLE, reversible=True, undo_handler=undo_create_file, timeout_s=15))
    registry.register(ToolSpec(
        "edit_file", "Change a text file: replace exact text (find/replace) or rewrite it (content). "
        "Shows the owner a diff first; undoable.", EditFileInput, edit_file, RiskTier.CONSEQUENTIAL,
        reversible=True, undo_handler=undo_edit_file, timeout_s=15, preview=preview_edit_file))
    registry.register(ToolSpec(
        "rename", "Rename a file or folder in place (undoable).", RenameInput, rename, RiskTier.REVERSIBLE,
        reversible=True, undo_handler=undo_rename, timeout_s=15))
    registry.register(ToolSpec(
        "copy", "Copy a file or folder (never overwrites; undoable).", CopyInput, copy, RiskTier.REVERSIBLE,
        reversible=True, undo_handler=undo_copy, timeout_s=600))
