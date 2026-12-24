"""Persisted "Always allow this exact action" rules (exact tool + exact arguments only)."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from datetime import UTC, datetime
from typing import Any

from jarvis.safety.redact import redact_text

SUMMARY_LIMIT = 200


def rule_summary(args: dict[str, Any]) -> str:
    """One redacted line saying what a rule allows: the command, or the argument values in order."""
    if isinstance(args.get("command"), str):
        text = args["command"]
    else:
        parts = [v if isinstance(v, str) else json.dumps(v, default=str)
                 for v in args.values() if v not in (None, "", [], {})]
        text = " · ".join(parts)
    line = " ".join(redact_text(text).split())
    return line if len(line) <= SUMMARY_LIMIT else line[: SUMMARY_LIMIT - 1] + "…"


def args_hash(args: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(args, sort_keys=True, default=str).encode("utf-8")).hexdigest()


class PermissionStore:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn

    def is_allowed(self, tool: str, args: dict[str, Any]) -> bool:
        row = self.conn.execute("SELECT 1 FROM permissions WHERE tool = ? AND exact_args_hash = ?",
                                (tool, args_hash(args))).fetchone()
        return row is not None

    def allow(self, tool: str, args: dict[str, Any]) -> None:
        self.conn.execute(
            "INSERT OR IGNORE INTO permissions(id, tool, exact_args_hash, scope, created_at, summary) "
            "VALUES (?, ?, ?, 'exact', ?, ?)",
            (uuid.uuid4().hex, tool, args_hash(args), datetime.now(UTC).isoformat(), rule_summary(args)),
        )
        self.conn.commit()

    def rules(self) -> list[dict[str, Any]]:
        """Every always-allow rule, newest first, for the Settings tab."""
        rows = self.conn.execute(
            "SELECT id, tool, summary, created_at FROM permissions ORDER BY created_at DESC, rowid DESC")
        return [{"id": r["id"], "tool": r["tool"], "summary": r["summary"] or "these exact details",
                 "created_at": r["created_at"]} for r in rows]

    def revoke(self, rule_id: str) -> bool:
        cursor = self.conn.execute("DELETE FROM permissions WHERE id = ?", (rule_id,))
        self.conn.commit()
        return cursor.rowcount > 0

    def revoke_all(self, tool: str | None = None) -> None:
        if tool:
            self.conn.execute("DELETE FROM permissions WHERE tool = ?", (tool,))
        else:
            self.conn.execute("DELETE FROM permissions")
        self.conn.commit()
