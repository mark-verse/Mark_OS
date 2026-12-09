"""Undo journal: every Tier 1 action stores its inverse so "undo that" can reverse it."""

from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import UTC, datetime
from typing import Any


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
        rows = self.conn.execute(
            "SELECT u.id, u.tool_call_id, u.inverse_action_json FROM undo_journal u "
            "JOIN tool_calls t ON t.id = u.tool_call_id WHERE u.undone_at IS NULL "
            "ORDER BY t.started_at DESC, u.rowid DESC LIMIT ?", (limit,),
        )
        return [{"id": r["id"], "tool_call_id": r["tool_call_id"],
                 "inverse": json.loads(r["inverse_action_json"])} for r in rows]

    def mark_undone(self, entry_id: str) -> None:
        self.conn.execute("UPDATE undo_journal SET undone_at = ? WHERE id = ?",
                          (datetime.now(UTC).isoformat(), entry_id))
        self.conn.commit()
