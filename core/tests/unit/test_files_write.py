"""File-writing tools: create_file, edit_file, rename and copy, with undo and card previews (temp dirs)."""

from __future__ import annotations

import shutil
import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from jarvis.audit.log import AuditLog
from jarvis.audit.undo import UndoJournal
from jarvis.config import data_dir
from jarvis.safety.path_guard import PathGuard
from jarvis.safety.policy import PolicyEngine, RequestContext
from jarvis.storage.db import open_database
from jarvis.tools import files_write
from jarvis.tools.executor import ApprovalOutcome, ApprovalRequest, ToolExecutor
from jarvis.tools.files import register_file_tools
from jarvis.tools.files_more import register_more_file_tools
from jarvis.tools.files_write import register_write_tools
from jarvis.tools.registry import ToolRegistry


class Harness:
    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.root = tmp_path / "root"
        self.docs = self.root / "Documents"
        self.docs.mkdir(parents=True)
        self.conn: sqlite3.Connection = open_database(tmp_path / "t.db")
        self.asked: list[ApprovalRequest] = []
        self.trashed: list[str] = []
        self.choice = "approve"
        registry = ToolRegistry()
        register_file_tools(registry)
        register_more_file_tools(registry)
        register_write_tools(registry)

        async def approver(request: ApprovalRequest) -> ApprovalOutcome:
            self.asked.append(request)
            return ApprovalOutcome(self.choice)  # type: ignore[arg-type]

        def fake_trash(path: str) -> None:
            self.trashed.append(path)
            target = Path(path)
            shutil.rmtree(target) if target.is_dir() else target.unlink()

        monkeypatch.setattr(files_write, "send2trash", fake_trash)
        self.executor = ToolExecutor(registry, PolicyEngine(PathGuard([self.root])), AuditLog(self.conn),
                                     UndoJournal(self.conn), approver)

    async def run(self, tool: str, **args: Any) -> Any:
        return await self.executor.execute(tool, args, RequestContext(user_text=f"please {tool}"))


@pytest.fixture
def h(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Harness:
    return Harness(tmp_path, monkeypatch)


async def test_create_file_and_undo_sends_it_to_the_recycle_bin(h: Harness) -> None:
    target = h.docs / "notes.txt"
    result = await h.run("create_file", path=str(target), content="buy milk\n")
    assert result.status == "ok" and not h.asked  # Tier 1: no card
    assert target.read_text() == "buy milk\n"

    report = await h.executor.undo_request()
    assert report.undone == ["Moved notes.txt to the Recycle Bin"]
    assert h.trashed == [str(target)] and not target.exists()


async def test_create_file_refuses_to_overwrite(h: Harness) -> None:
    existing = h.docs / "keep.txt"
    existing.write_text("precious")
    result = await h.run("create_file", path=str(existing), content="oops")
    assert result.status == "error" and "already exists" in result.summary
    assert existing.read_text() == "precious"
    missing = await h.run("create_file", path=str(h.docs / "nope" / "a.txt"), content="x")
    assert missing.status == "error" and "does not exist" in missing.summary


async def test_undo_create_file_refuses_after_the_file_changed(h: Harness) -> None:
    target = h.docs / "notes.txt"
    await h.run("create_file", path=str(target), content="v1")
    target.write_text("the owner kept typing")
    report = await h.executor.undo_request()
    assert not report.undone and "changed" in report.failed[0]
    assert target.exists() and not h.trashed


async def test_edit_file_find_replace_and_undo_restores_the_original(h: Harness) -> None:
    target = h.docs / "letter.txt"
    target.write_text("hello old world\nsecond line\n")
    result = await h.run("edit_file", path=str(target), find="old", replace="new")
    assert result.status == "ok" and h.asked[0].tool == "edit_file"  # Tier 2: a card first
    assert target.read_text() == "hello new world\nsecond line\n"
    backups = list((data_dir() / "undo_backups").iterdir())
    assert len(backups) == 1

    report = await h.executor.undo_request()
    assert report.undone == ["Restored letter.txt to how it was before my edit"]
    assert target.read_text() == "hello old world\nsecond line\n"
    assert not backups[0].exists()


async def test_undo_edit_refuses_after_someone_else_changed_the_file(h: Harness) -> None:
    target = h.docs / "letter.txt"
    target.write_text("draft")
    await h.run("edit_file", path=str(target), content="my rewrite")
    target.write_text("the owner's own change")
    report = await h.executor.undo_request()
    assert "changed" in report.failed[0] and target.read_text() == "the owner's own change"


async def test_edit_file_needs_a_unique_match(h: Harness) -> None:
    target = h.docs / "a.txt"
    target.write_text("a a")
    twice = await h.run("edit_file", path=str(target), find="a", replace="b")
    assert twice.status == "error" and "2 times" in twice.summary
    missing = await h.run("edit_file", path=str(target), find="zzz", replace="b")
    assert missing.status == "error" and "not in the file" in missing.summary
    every = await h.run("edit_file", path=str(target), find="a", replace="b", replace_all=True)
    assert every.status == "ok" and target.read_text() == "b b"


async def test_edit_file_rewrite_keeps_crlf(h: Harness) -> None:
    target = h.docs / "list.txt"
    target.write_bytes(b"one\r\ntwo\r\n")
    assert (await h.run("edit_file", path=str(target), find="one\ntwo", replace="one\n2")).status == "ok"
    assert target.read_bytes() == b"one\r\n2\r\n"
    assert (await h.run("edit_file", path=str(target), content="uno\ndos\n")).status == "ok"
    assert target.read_bytes() == b"uno\r\ndos\r\n"


async def test_edit_file_refuses_binary_and_large_files(h: Harness) -> None:
    binary = h.docs / "image.bin"
    binary.write_bytes(b"\x89PNG\x00\x01")
    result = await h.run("edit_file", path=str(binary), content="x")
    assert result.status == "error" and "binary" in result.summary
    big = h.docs / "big.txt"
    big.write_text("x" * 1_000_001)
    result = await h.run("edit_file", path=str(big), content="x")
    assert result.status == "error" and "1 MB" in result.summary


@pytest.mark.parametrize("args", [{}, {"find": "a"}, {"find": "", "replace": "b"},
                                  {"find": "a", "replace": "b", "content": "c"}])
async def test_edit_file_needs_find_and_replace_or_content(h: Harness, args: dict[str, Any]) -> None:
    target = h.docs / "a.txt"
    target.write_text("a")
    result = await h.run("edit_file", path=str(target), **args)
    assert result.status == "error" and "invalid arguments" in result.summary and target.read_text() == "a"


async def test_edit_file_card_shows_a_diff(h: Harness) -> None:
    target = h.docs / "letter.txt"
    target.write_text("hello old world\n")
    h.choice = "deny"
    await h.run("edit_file", path=str(target), find="old", replace="new")
    preview = h.asked[0].preview or ""
    assert "-hello old world" in preview and "+hello new world" in preview
    assert target.read_text() == "hello old world\n"  # denied: untouched

    await h.run("edit_file", path=str(target), find="missing", replace="x")
    assert "can't be applied" in (h.asked[1].preview or "")


async def test_rename_and_undo(h: Harness) -> None:
    source = h.docs / "Q3 report & notes.txt"
    source.write_text("numbers")
    result = await h.run("rename", path=str(source), new_name="Q3 final & v2.txt")
    assert result.status == "ok" and not h.asked
    renamed = h.docs / "Q3 final & v2.txt"
    assert renamed.read_text() == "numbers" and not source.exists()

    report = await h.executor.undo_request()
    assert report.undone == ["Renamed Q3 final & v2.txt back to Q3 report & notes.txt"]
    assert source.exists() and not renamed.exists()


@pytest.mark.parametrize("new_name", ["..", ".", "a/b", "a\\b", "", "   ", "c:x", "a|b", "what?.txt"])
async def test_rename_rejects_paths_in_new_name(h: Harness, new_name: str) -> None:
    source = h.docs / "a.txt"
    source.write_text("x")
    result = await h.run("rename", path=str(source), new_name=new_name)
    assert result.status == "error" and source.exists()


async def test_rename_refuses_a_name_that_is_taken(h: Harness) -> None:
    (h.docs / "a.txt").write_text("a")
    (h.docs / "b.txt").write_text("b")
    result = await h.run("rename", path=str(h.docs / "a.txt"), new_name="b.txt")
    assert result.status == "error" and "already exists" in result.summary
    assert (h.docs / "b.txt").read_text() == "b"


async def test_copy_file_and_folder_and_undo(h: Harness) -> None:
    (h.docs / "a.txt").write_text("a")
    project = h.docs / "Project"
    (project / "src").mkdir(parents=True)
    (project / "src" / "main.py").write_text("print(1)")
    backup = h.root / "Backup"
    backup.mkdir()

    assert (await h.run("copy", source=str(h.docs / "a.txt"), destination=str(backup))).status == "ok"
    assert (await h.run("copy", source=str(project), destination=str(backup / "Project-copy"))).status == "ok"
    assert (backup / "a.txt").read_text() == "a"
    assert (backup / "Project-copy" / "src" / "main.py").read_text() == "print(1)"

    await h.executor.undo_request()
    await h.executor.undo_request()
    assert sorted(Path(p).name for p in h.trashed) == ["Project-copy", "a.txt"]
    assert (h.docs / "a.txt").exists() and (project / "src" / "main.py").exists()  # originals untouched


async def test_copy_refuses_overwrites_and_a_folder_into_itself(h: Harness) -> None:
    (h.docs / "a.txt").write_text("new")
    backup = h.root / "Backup"
    backup.mkdir()
    (backup / "a.txt").write_text("old")
    clash = await h.run("copy", source=str(h.docs / "a.txt"), destination=str(backup))
    assert clash.status == "error" and (backup / "a.txt").read_text() == "old"
    inside = await h.run("copy", source=str(h.docs), destination=str(h.docs / "Documents-copy"))
    assert inside.status == "error" and "into itself" in inside.summary


async def test_undo_copied_folder_refuses_after_files_were_added(h: Harness) -> None:
    project = h.docs / "Project"
    project.mkdir()
    (project / "a.txt").write_text("a")
    await h.run("copy", source=str(project), destination=str(h.root / "Copy"))
    (h.root / "Copy" / "mine.txt").write_text("the owner's new file")
    report = await h.executor.undo_request()
    assert "changed" in report.failed[0] and not h.trashed


async def test_delete_card_lists_the_files(h: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    from jarvis.tools import files_more

    monkeypatch.setattr(files_more, "send2trash", lambda p: None)
    paths = [h.docs / "old.tmp", h.docs / "cache.tmp"]
    for p in paths:
        p.write_text("junk")
    await h.run("delete", paths=[str(p) for p in paths])
    preview = h.asked[0].preview or ""
    assert "Recycle Bin" in preview and "old.tmp" in preview and "cache.tmp" in preview


@pytest.mark.parametrize("make_args", [
    lambda root: ("rename", {"path": str(root), "new_name": "Gone"}),
    lambda root: ("move", {"source": str(root), "destination": str(root.parent / "elsewhere")}),
    lambda root: ("delete", {"paths": [str(root)]}),
])
async def test_an_allowed_folder_itself_cannot_be_moved_renamed_or_deleted(
        h: Harness, make_args: Callable[[Path], tuple[str, dict[str, Any]]]) -> None:
    tool, args = make_args(h.root)
    result = await h.executor.execute(tool, args, RequestContext(user_text="tidy up"))
    assert result.status == "blocked" and "allowed folders" in result.summary
    assert h.root.exists() and not h.asked


async def test_tamil_names_and_a_bom_survive(h: Harness) -> None:
    created = h.docs / "குறிப்பு & notes.txt"
    assert (await h.run("create_file", path=str(created), content="வணக்கம்\n")).status == "ok"
    assert (await h.run("rename", path=str(created), new_name="பட்டியல்.txt")).status == "ok"
    renamed = h.docs / "பட்டியல்.txt"
    assert renamed.read_text(encoding="utf-8") == "வணக்கம்\n"

    with_bom = h.docs / "bom.txt"
    with_bom.write_bytes(b"\xef\xbb\xbfhello\r\n")
    assert (await h.run("edit_file", path=str(with_bom), find="hello", replace="vanakkam")).status == "ok"
    assert with_bom.read_bytes() == b"\xef\xbb\xbfvanakkam\r\n"


def _failing_writes(monkeypatch: pytest.MonkeyPatch, target: Path, failures: int) -> None:
    """The next `failures` writes to `target` stop partway (as on a full disk) and raise."""
    real_write = Path.write_bytes
    left = {"n": failures}

    def write_bytes(self: Path, data: bytes) -> int:
        if self == target and left["n"] > 0:
            left["n"] -= 1
            real_write(self, data[:3])
            raise OSError(28, "No space left on device")
        return real_write(self, data)

    monkeypatch.setattr(Path, "write_bytes", write_bytes)


async def test_edit_file_failed_write_puts_the_original_back(h: Harness,
                                                              monkeypatch: pytest.MonkeyPatch) -> None:
    target = h.docs / "notes.txt"
    target.write_bytes(b"hello world\n")
    _failing_writes(monkeypatch, target, failures=1)
    result = await h.run("edit_file", path=str(target), find="world", replace="there")
    assert result.status == "error" and "No space left" in result.summary
    assert target.read_bytes() == b"hello world\n"  # the half-written change was undone at once
    assert list((data_dir() / "undo_backups").glob("*.bak")) == []


async def test_edit_file_keeps_the_saved_copy_when_the_original_cannot_be_put_back(
        h: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    target = h.docs / "notes.txt"
    target.write_bytes(b"hello world\n")
    _failing_writes(monkeypatch, target, failures=2)  # the change and the repair both fail
    result = await h.run("edit_file", path=str(target), find="world", replace="there")
    backups = list((data_dir() / "undo_backups").glob("*.bak"))
    assert result.status == "error" and len(backups) == 1
    assert backups[0].read_bytes() == b"hello world\n"  # the only full copy of the original survives
    assert str(backups[0]) in result.summary  # and the owner is told where it is
