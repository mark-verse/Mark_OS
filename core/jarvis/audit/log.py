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

    def query(self, tool: str | None = None, tier: int | None = None, since: str | None = None,
              limit: int = 100) -> list[dict[str, Any]]:
        """The activity log the window shows, newest first. `since` is an ISO time (any offset); an entry
        is `undoable` while its undo journal entry has not been used."""
        clauses: list[str] = []
        params: list[Any] = []
        if tool:
            clauses.append("t.tool = ?")
            params.append(tool)
        if tier is not None:
            clauses.append("t.risk_tier = ?")
            params.append(tier)
        if since:
            clauses.append("t.started_at >= ?")
            params.append(datetime.fromisoformat(since).astimezone(UTC).isoformat(timespec="microseconds"))
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = self.conn.execute(
            "SELECT t.id, t.tool, t.args_json, t.risk_tier, t.decision, t.status, t.result_summary, t.error, "
            "t.started_at, EXISTS(SELECT 1 FROM undo_journal u WHERE u.tool_call_id = t.id "
            f"AND u.undone_at IS NULL) AS undoable FROM tool_calls t{where} "
            "ORDER BY t.started_at DESC, t.rowid DESC LIMIT ?", (*params, max(1, min(limit, 500))))
        return [{"id": r["id"], "tool": r["tool"], "args": json.loads(r["args_json"]),
                 "risk_tier": r["risk_tier"], "decision": r["decision"], "status": r["status"],
                 "summary": r["result_summary"] or r["error"] or "", "started_at": r["started_at"] or "",
                 "undoable": bool(r["undoable"])} for r in rows]

    def recent(self, limit: int = 50, tool: str | None = None) -> list[dict[str, Any]]:
        sql = "SELECT * FROM tool_calls"
        params: tuple[Any, ...] = ()
        if tool:
            sql += " WHERE tool = ?"
            params = (tool,)
        sql += " ORDER BY started_at DESC LIMIT ?"
        return [dict(r) for r in self.conn.execute(sql, (*params, limit))]
