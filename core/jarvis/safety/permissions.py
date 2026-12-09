"""Persisted "Always allow this exact action" rules (exact tool + exact arguments only)."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from datetime import UTC, datetime
from typing import Any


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
            "INSERT OR IGNORE INTO permissions(id, tool, exact_args_hash, scope, created_at) "
            "VALUES (?, ?, ?, 'exact', ?)",
            (uuid.uuid4().hex, tool, args_hash(args), datetime.now(UTC).isoformat()),
        )
        self.conn.commit()

    def revoke_all(self, tool: str | None = None) -> None:
        if tool:
            self.conn.execute("DELETE FROM permissions WHERE tool = ?", (tool,))
        else:
            self.conn.execute("DELETE FROM permissions")
        self.conn.commit()
