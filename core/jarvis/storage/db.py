"""SQLite connection helper and migration runner (PRAGMA user_version tracks the schema)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from jarvis.storage.migrations import MIGRATIONS


def connect(path: Path | str) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    if str(path) != ":memory:":
        conn.execute("PRAGMA journal_mode = WAL")
    return conn


def schema_version(conn: sqlite3.Connection) -> int:
    return int(conn.execute("PRAGMA user_version").fetchone()[0])


def migrate(conn: sqlite3.Connection) -> int:
    """Apply pending migrations atomically, one by one. Returns the new schema version."""
    current = schema_version(conn)
    for index, script in enumerate(MIGRATIONS[current:], start=current + 1):
        try:
            conn.execute("BEGIN")
            for statement in _split(script):
                conn.execute(statement)
            conn.execute(f"PRAGMA user_version = {index}")
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
    return schema_version(conn)


def _split(script: str) -> list[str]:
    """Split a migration into statements, keeping CREATE TRIGGER ... END blocks intact."""
    statements: list[str] = []
    buffer = ""
    for line in script.splitlines(keepends=True):
        buffer += line
        if sqlite3.complete_statement(buffer):
            if buffer.strip():
                statements.append(buffer.strip())
            buffer = ""
    if buffer.strip():
        statements.append(buffer.strip())
    return statements


def open_database(path: Path | str) -> sqlite3.Connection:
    conn = connect(path)
    migrate(conn)
    return conn
