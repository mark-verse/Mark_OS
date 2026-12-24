"""The activity log the window shows: filters by tool, tier and date, and what can still be undone."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from jarvis.audit.log import AuditLog
from jarvis.audit.undo import UndoJournal
from jarvis.storage.db import open_database


def _log(tmp_path: Path) -> tuple[AuditLog, UndoJournal]:
    conn = open_database(tmp_path / "a.db")
    return AuditLog(conn), UndoJournal(conn)


def _entry(log: AuditLog, tool: str, tier: int, days_ago: float = 0, args: dict | None = None) -> str:
    call_id = log.begin(tool, args or {"path": "C:/Users/me/Documents/a.txt"}, tier, "allow", False)
    log.finish(call_id, "ok", f"{tool} worked")
    started = (datetime.now(UTC) - timedelta(days=days_ago)).isoformat()
    log.conn.execute("UPDATE tool_calls SET started_at = ? WHERE id = ?", (started, call_id))
    log.conn.commit()
    return call_id


def test_query_filters_by_tool_tier_and_date(tmp_path: Path) -> None:
    log, _ = _log(tmp_path)
    old = _entry(log, "move", 1, days_ago=10)
    moved = _entry(log, "move", 1, days_ago=1)
    listed = _entry(log, "list_dir", 0)
    ran = _entry(log, "run_command", 2, args={"command": "npm test", "api_key": "AIzaSy" + "x" * 33})
    assert [e["id"] for e in log.query()] == [ran, listed, moved, old]  # newest first
    assert [e["id"] for e in log.query(tool="move")] == [moved, old]
    assert [e["id"] for e in log.query(tier=1)] == [moved, old]
    week_ago = (datetime.now(UTC) - timedelta(days=7)).isoformat()
    assert [e["id"] for e in log.query(since=week_ago)] == [ran, listed, moved]
    assert [e["id"] for e in log.query(limit=1)] == [ran]
    entry = log.query(tool="run_command")[0]
    assert entry["args"] == {"command": "npm test", "api_key": "[REDACTED]"}  # stored redacted
    assert (entry["tool"], entry["risk_tier"], entry["decision"], entry["status"], entry["summary"]) == \
        ("run_command", 2, "allow", "ok", "run_command worked")
    assert entry["started_at"]


def test_query_marks_undoable_entries(tmp_path: Path) -> None:
    log, journal = _log(tmp_path)
    kept = _entry(log, "move", 1)
    undone = _entry(log, "rename", 1)
    plain = _entry(log, "list_dir", 0)
    journal.record(kept, {"tool": "move", "moves": []})
    journal.record(undone, {"tool": "rename", "moves": []})
    journal.mark_undone(journal.entry_for_call(undone)["id"])  # type: ignore[index]
    flags = {e["id"]: e["undoable"] for e in log.query()}
    assert flags == {kept: True, undone: False, plain: False}
