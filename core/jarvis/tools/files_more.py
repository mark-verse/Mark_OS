"""More file tools: read_file, file_info, search_files (Tier 0), create_folder (Tier 1), delete (Tier 2).

Delete always goes to the OS trash (Recycle Bin) via send2trash; permanent deletion is Tier 3.
"""

from __future__ import annotations

import asyncio
import fnmatch
import os
import time
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, model_validator
from send2trash import send2trash

from jarvis.safety.tiers import RiskTier
from jarvis.tools.registry import ToolRegistry, ToolResult, ToolSpec
from jarvis.tools.textract import PDF_SUFFIX, TRUNCATED, decode_text, extract_text

MAX_READ_BYTES = 200_000
MAX_CONTENT_SCAN_BYTES = 2_000_000
SEARCH_BUDGET_S = 45.0  # stop looking inside files after this, so the 60-second tool timeout never hits


class PathInput(BaseModel):
    path: str = Field(description="Absolute path inside your allowed folders")


class SearchInput(BaseModel):
    path: str = Field(description="Absolute folder to search (recursively)")
    name_pattern: str = Field("*", description="Glob for file names, e.g. '*lease*.pdf'")
    modified_within_days: int | None = Field(None, ge=1, le=3650)
    modified_after: date | None = Field(None, description="Only files modified on or after this day "
                                        "(YYYY-MM-DD, local time)")
    modified_before: date | None = Field(None, description="Only files modified on or before this day "
                                         "(YYYY-MM-DD, local time)")
    content_contains: str | None = Field(None, description="Case-insensitive text to find inside text "
                                         "files and PDFs")
    max_results: int = Field(50, ge=1, le=500)

    @model_validator(mode="after")
    def _ordered_days(self) -> SearchInput:
        if self.modified_after and self.modified_before and self.modified_after > self.modified_before:
            raise ValueError("modified_after is later than modified_before")
        return self


class DeleteInput(BaseModel):
    paths: list[str] = Field(description="Absolute paths to move to the Recycle Bin",
                             min_length=1, max_length=200)

    @property
    def path(self) -> str:  # first path, for display
        return self.paths[0]


async def read_file(args: PathInput) -> ToolResult:
    def _read() -> str:
        path = Path(args.path)
        if path.suffix.lower() == PDF_SUFFIX:
            pdf = extract_text(path, MAX_READ_BYTES)
            if pdf is None:
                raise ValueError(f"I couldn't read {path.name}: it may be password-protected, damaged or "
                                 "over 20 MB")
            if not pdf.replace(TRUNCATED, "").strip():
                raise ValueError(f"{path.name} has no selectable text (it may be a scanned image)")
            return pdf
        with open(path, "rb") as handle:
            raw = handle.read(MAX_READ_BYTES + 1)
        text = decode_text(raw[:MAX_READ_BYTES])
        if text is None:
            raise ValueError(f"{path.name} looks like a binary file; I can read text files and PDFs")
        return text + (TRUNCATED if len(raw) > MAX_READ_BYTES else "")

    return ToolResult(summary=await asyncio.to_thread(_read), untrusted=True)


async def file_info(args: PathInput) -> ToolResult:
    st = os.stat(args.path)
    info = {"path": args.path, "is_dir": os.path.isdir(args.path), "size": st.st_size,
            "modified": datetime.fromtimestamp(st.st_mtime, UTC).isoformat()}
    return ToolResult(summary=str(info), data=info)


async def search_files(args: SearchInput) -> ToolResult:
    def _search() -> tuple[list[dict[str, Any]], bool]:
        cutoff = time.time() - args.modified_within_days * 86400 if args.modified_within_days else None
        after = _local_day_start(args.modified_after) if args.modified_after else None
        before = _local_day_start(args.modified_before + timedelta(days=1)) if args.modified_before else None
        needle = args.content_contains.lower() if args.content_contains else None
        deadline = time.monotonic() + SEARCH_BUDGET_S
        hits: list[dict[str, Any]] = []
        for dirpath, dirnames, filenames in os.walk(args.path):
            dirnames[:] = [d for d in dirnames if not d.startswith(".")]
            for name in filenames:
                if not fnmatch.fnmatch(name.lower(), args.name_pattern.lower()):
                    continue
                full = Path(dirpath) / name
                try:
                    st = full.stat()
                except OSError:
                    continue
                if (cutoff and st.st_mtime < cutoff) or (after and st.st_mtime < after) \
                        or (before and st.st_mtime >= before):
                    continue
                if needle:
                    if time.monotonic() > deadline:
                        return hits, True
                    suffix = full.suffix.lower()
                    if suffix != PDF_SUFFIX and st.st_size > MAX_CONTENT_SCAN_BYTES:
                        continue
                    text = extract_text(full, MAX_CONTENT_SCAN_BYTES)
                    if text is None or needle not in text.lower():
                        continue
                hits.append({"path": str(full), "size": st.st_size,
                             "modified": datetime.fromtimestamp(st.st_mtime, UTC).isoformat()})
                if len(hits) >= args.max_results:
                    return hits, False
        return hits, False

    hits, stopped = await asyncio.to_thread(_search)
    listing = "\n".join(h["path"] for h in hits)
    note = f"\n(Stopped looking inside files after {int(SEARCH_BUDGET_S)} seconds; there may be more.)" \
        if stopped else ""
    return ToolResult(summary=f"{len(hits)} match(es)\n{listing}{note}", data=hits, untrusted=True)


def _local_day_start(day: date) -> float:
    """Midnight at the start of `day` on this computer's clock, as a timestamp."""
    return datetime.combine(day, datetime.min.time()).timestamp()


async def create_folder(args: PathInput) -> ToolResult:
    target = Path(args.path)
    if target.exists():
        raise FileExistsError(f"{target} already exists")
    target.mkdir(parents=True)
    return ToolResult(summary=f"Created folder {target}", inverse={"path": str(target)})


async def undo_create_folder(inverse: dict[str, Any]) -> str:
    target = Path(inverse["path"])
    if any(target.iterdir()):
        raise OSError(f"cannot undo: {target} is no longer empty")
    target.rmdir()  # removing a folder we created that is still empty; nothing is lost
    return f"Removed the empty folder {target}"


_PREVIEW_ITEMS = 30
_COUNT_LIMIT = 10_000


def _describe(path: Path) -> str:
    """One card line: the path, plus how much a folder holds (counted up to a limit)."""
    if not path.exists():
        return f"- {path} (not found)"
    if not path.is_dir():
        return f"- {path}"
    count = 0
    for _ in path.rglob("*"):
        count += 1
        if count >= _COUNT_LIMIT:
            return f"- {path} (folder with {_COUNT_LIMIT:,}+ items)"
    return f"- {path} (folder with {count} {'item' if count == 1 else 'items'})"


async def preview_delete(args: DeleteInput) -> str | None:
    def _lines() -> list[str]:
        lines = [f"These go to the Recycle Bin ({len(args.paths)}):"]
        lines += [_describe(Path(p)) for p in args.paths[:_PREVIEW_ITEMS]]
        if len(args.paths) > _PREVIEW_ITEMS:
            lines.append(f"... and {len(args.paths) - _PREVIEW_ITEMS} more")
        return lines

    return "\n".join(await asyncio.to_thread(_lines))


async def delete(args: DeleteInput) -> ToolResult:
    missing = [p for p in args.paths if not os.path.exists(p)]
    if missing:
        raise FileNotFoundError(f"not found: {', '.join(missing[:5])}")
    for p in args.paths:
        await asyncio.to_thread(send2trash, p)
    return ToolResult(summary=f"Moved {len(args.paths)} item(s) to the Recycle Bin.")


def register_more_file_tools(registry: ToolRegistry) -> None:
    registry.register(ToolSpec("read_file", "Read a text file (truncated).", PathInput, read_file,
                               RiskTier.READ_ONLY, timeout_s=15, private_data="file_content"))
    registry.register(ToolSpec("file_info", "Size and dates of a file or folder.", PathInput, file_info,
                               RiskTier.READ_ONLY, timeout_s=5))
    registry.register(ToolSpec("search_files", "Find files by name, modified date and text content.",
                               SearchInput, search_files, RiskTier.READ_ONLY, timeout_s=60))
    registry.register(ToolSpec("create_folder", "Create a folder (undoable).", PathInput, create_folder,
                               RiskTier.REVERSIBLE, reversible=True, undo_handler=undo_create_folder,
                               timeout_s=10))
    registry.register(ToolSpec("delete", "Move files to the Recycle Bin (needs approval).", DeleteInput,
                               delete, RiskTier.CONSEQUENTIAL, timeout_s=60, preview=preview_delete))
