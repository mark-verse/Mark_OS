"""Audit log: every tool call is recorded before and after it executes (spec 6.6)."""

from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import UTC, datetime
from typing import Any

from jarvis.safety.redact import redact


def _now() -> str:
    return datetime.now(UTC).isoformat()


class AuditLog:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn

    def begin(self, tool: str, args: dict[str, Any], tier: int, decision: str,
              untrusted_context: bool, message_id: str | None = None, request_id: str | None = None) -> str:
        """Write the 'before' entry. Returns the tool_call id."""
        call_id = uuid.uuid4().hex
        self.conn.execute(
            "INSERT INTO tool_calls(id, message_id, request_id, tool, args_json, risk_tier, decision, "
            "untrusted_context, status, started_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'started', ?)",
            (call_id, message_id, request_id, tool, json.dumps(redact(args)), tier, decision,
             int(untrusted_context), _now()),
        )
        self.conn.commit()
        return call_id

    def set_decision(self, call_id: str, decision: str, approved_via: str | None) -> None:
        self.conn.execute("UPDATE tool_calls SET decision = ?, approved_via = ? WHERE id = ?",
                          (decision, approved_via, call_id))
        self.conn.commit()

    def finish(self, call_id: str, status: str, result_summary: str = "", error: str | None = None) -> None:
        """Write the 'after' entry."""
        self.conn.execute(
            "UPDATE tool_calls SET status = ?, result_summary = ?, error = ?, finished_at = ? WHERE id = ?",
            (status, redact(result_summary)[:2000], error, _now(), call_id),
        )
        self.conn.commit()

    def recent(self, limit: int = 50, tool: str | None = None) -> list[dict[str, Any]]:
        sql = "SELECT * FROM tool_calls"
        params: tuple[Any, ...] = ()
        if tool:
            sql += " WHERE tool = ?"
            params = (tool,)
        sql += " ORDER BY started_at DESC LIMIT ?"
        return [dict(r) for r in self.conn.execute(sql, (*params, limit))]
