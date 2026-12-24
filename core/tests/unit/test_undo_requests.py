"""Undo per request: "undo that" reverses every reversible action of the last request (temp dirs only)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from jarvis.audit.log import AuditLog
from jarvis.audit.undo import UndoJournal
from jarvis.safety.path_guard import PathGuard
from jarvis.safety.policy import PolicyEngine, RequestContext
from jarvis.storage.db import open_database
from jarvis.storage.migrations import MIGRATIONS
from jarvis.tools.executor import ApprovalOutcome, ApprovalRequest, ToolExecutor
from jarvis.tools.files import register_file_tools
from jarvis.tools.files_more import register_more_file_tools
from jarvis.tools.registry import ToolRegistry


async def _never_asked(request: ApprovalRequest) -> ApprovalOutcome:
    raise AssertionError(f"unexpected approval card for {request.tool}")


def _executor(conn: sqlite3.Connection, root: Path) -> ToolExecutor:
    registry = ToolRegistry()
    register_file_tools(registry)
    register_more_file_tools(registry)
    return ToolExecutor(registry, PolicyEngine(PathGuard([root])), AuditLog(conn), UndoJournal(conn),
                        _never_asked)


def _setup(tmp_path: Path) -> tuple[sqlite3.Connection, Path, Path]:
    root = tmp_path / "root"
    downloads = root / "Downloads"
    downloads.mkdir(parents=True)
    for name in ("a.txt", "b.txt", "c.txt"):
        (downloads / name).write_text(name)
    return open_database(tmp_path / "t.db"), root, downloads


async def _organize(executor: ToolExecutor, downloads: Path) -> tuple[Path, Path]:
    """Request A makes a folder and moves two files into it; request B moves a third file."""
    sorted_dir, archive = downloads / "Sorted", downloads / "Archive"
    first = RequestContext(user_text="organize my downloads")
    assert (await executor.execute("create_folder", {"path": str(sorted_dir)}, first)).status == "ok"
    for name in ("a.txt", "b.txt"):
        moved = await executor.execute("move", {"source": str(downloads / name),
                                                "destination": str(sorted_dir)}, first)
        assert moved.status == "ok"
    archive.mkdir()
    second = RequestContext(user_text="move c to the archive")
    moved = await executor.execute("move", {"source": str(downloads / "c.txt"), "destination": str(archive)},
                                   second)
    assert moved.status == "ok"
    return sorted_dir, archive


def test_migration_0003_adds_request_and_summary_columns(tmp_path: Path) -> None:
    conn = open_database(tmp_path / "t.db")

    def columns(table: str) -> set[str]:
        return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}

    assert "request_id" in columns("tool_calls")
    assert "summary" in columns("permissions")
    assert "searches" in columns("brain_usage")
    assert conn.execute("PRAGMA user_version").fetchone()[0] == len(MIGRATIONS) == 3


async def test_undo_reverses_every_action_of_the_last_request(tmp_path: Path) -> None:
    conn, root, downloads = _setup(tmp_path)
    executor = _executor(conn, root)
    sorted_dir, archive = await _organize(executor, downloads)

    latest = await executor.undo_request()  # only request B
    assert len(latest.undone) == 1 and not latest.failed
    assert (downloads / "c.txt").exists() and not (archive / "c.txt").exists()
    assert (sorted_dir / "a.txt").exists()  # request A untouched so far

    earlier = await executor.undo_request()  # all of request A, newest first
    assert len(earlier.undone) == 3 and not earlier.failed
    assert (downloads / "a.txt").read_text() == "a.txt" and (downloads / "b.txt").exists()
    assert not sorted_dir.exists()  # emptied by the moves, then removed

    assert (await executor.undo_request()).nothing


async def test_undo_continues_past_a_failed_step_and_keeps_it_pending(tmp_path: Path) -> None:
    conn, root, downloads = _setup(tmp_path)
    executor = _executor(conn, root)
    sorted_dir, _ = await _organize(executor, downloads)
    await executor.undo_request()  # request B
    (downloads / "a.txt").write_text("a new file with the old name")

    report = await executor.undo_request()
    assert len(report.failed) == 2  # a.txt cannot go back, so Sorted is not empty either
    assert any("a.txt" in line for line in report.failed)
    assert (downloads / "b.txt").exists() and (sorted_dir / "a.txt").exists()
    still_pending = UndoJournal(conn).latest_request_entries()
    assert {entry["inverse"]["tool"] for entry in still_pending} == {"move", "create_folder"}

    (downloads / "a.txt").unlink()  # the owner clears the way and asks again
    retry = await executor.undo_request()
    assert len(retry.undone) == 2 and not retry.failed and not sorted_dir.exists()


async def test_undo_call_reverses_only_that_action(tmp_path: Path) -> None:
    conn, root, downloads = _setup(tmp_path)
    executor = _executor(conn, root)
    sorted_dir, _ = await _organize(executor, downloads)
    row = conn.execute(
        "SELECT id FROM tool_calls WHERE tool = 'move' AND args_json LIKE '%b.txt%'").fetchone()

    report = await executor.undo_call(row["id"])
    assert len(report.undone) == 1
    assert (downloads / "b.txt").exists() and (sorted_dir / "a.txt").exists()
    assert (await executor.undo_call(row["id"])).nothing  # already undone
    assert (await executor.undo_call("no-such-call")).nothing


async def test_undo_refuses_paths_now_outside_allowed_roots(tmp_path: Path) -> None:
    conn, root, downloads = _setup(tmp_path)
    await _organize(_executor(conn, root), downloads)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    narrowed = _executor(conn, elsewhere)  # the allowed folders changed since

    report = await narrowed.undo_request()
    assert not report.undone and len(report.failed) == 1
    assert "allowed folders" in report.failed[0]
    assert (downloads / "Archive" / "c.txt").exists()


async def test_undo_is_audited(tmp_path: Path) -> None:
    conn, root, downloads = _setup(tmp_path)
    executor = _executor(conn, root)
    await _organize(executor, downloads)
    await executor.undo_request()
    row = conn.execute("SELECT status, request_id FROM tool_calls WHERE tool = 'undo:move'").fetchone()
    assert row is not None and row["status"] == "ok" and row["request_id"]


async def test_each_request_gets_its_own_id_in_the_audit_log(tmp_path: Path) -> None:
    conn, root, downloads = _setup(tmp_path)
    await _organize(_executor(conn, root), downloads)
    ids = [r["request_id"] for r in conn.execute("SELECT request_id FROM tool_calls ORDER BY rowid")]
    assert ids[0] == ids[1] == ids[2] != ids[3]
