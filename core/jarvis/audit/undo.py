"""Undo journal: every Tier 1 action stores its inverse so "undo that" can reverse it.

Entries are grouped by the request that made them (tool_calls.request_id), so "undo that" reverses a
whole request, newest action first. Order is the order actions finished (the journal's row order).
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import UTC, datetime
from typing import Any

_SELECT = ("SELECT u.id, u.tool_call_id, u.inverse_action_json, t.request_id FROM undo_journal u "
           "JOIN tool_calls t ON t.id = u.tool_call_id WHERE u.undone_at IS NULL")


def _entry(row: sqlite3.Row) -> dict[str, Any]:
    return {"id": row["id"], "tool_call_id": row["tool_call_id"], "request_id": row["request_id"],
            "inverse": json.loads(row["inverse_action_json"])}


class UndoJournal:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn

    def record(self, tool_call_id: str, inverse_action: dict[str, Any]) -> str:
        entry_id = uuid.uuid4().hex
        self.conn.execute(
            "INSERT INTO undo_journal(id, tool_call_id, inverse_action_json) VALUES (?, ?, ?)",
            (entry_id, tool_call_id, json.dumps(inverse_action)),
        )
        self.conn.commit()
        return entry_id

    def pending(self, limit: int = 20) -> list[dict[str, Any]]:
        """Not-yet-undone entries, most recent first."""
        rows = self.conn.execute(_SELECT + " ORDER BY u.rowid DESC LIMIT ?", (limit,))
        return [_entry(r) for r in rows]

    def latest_request_entries(self) -> list[dict[str, Any]]:
        """Pending entries of the newest request that still has one, newest first.

        An entry without a request id (written before requests were tracked) is a group of its own.
        """
        newest = self.conn.execute(_SELECT + " ORDER BY u.rowid DESC LIMIT 1").fetchone()
        if newest is None:
            return []
        if newest["request_id"] is None:
            return [_entry(newest)]
        rows = self.conn.execute(_SELECT + " AND t.request_id = ? ORDER BY u.rowid DESC",
                                 (newest["request_id"],))
        return [_entry(r) for r in rows]

    def entry_for_call(self, tool_call_id: str) -> dict[str, Any] | None:
        """The pending entry of one tool call, or None (no such call, not undoable, or already undone)."""
        row = self.conn.execute(_SELECT + " AND u.tool_call_id = ?", (tool_call_id,)).fetchone()
        return _entry(row) if row is not None else None

    def pending_call_ids(self, call_ids: list[str]) -> set[str]:
        """Which of these tool calls can still be undone."""
        if not call_ids:
            return set()
        marks = ",".join("?" for _ in call_ids)
        rows = self.conn.execute(
            f"SELECT tool_call_id FROM undo_journal WHERE undone_at IS NULL AND tool_call_id IN ({marks})",
            call_ids)
        return {r["tool_call_id"] for r in rows}

    def mark_undone(self, entry_id: str) -> None:
        self.conn.execute("UPDATE undo_journal SET undone_at = ? WHERE id = ?",
                          (datetime.now(UTC).isoformat(), entry_id))
        self.conn.commit()
