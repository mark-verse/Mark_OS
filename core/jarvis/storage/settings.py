"""Small key/value settings stored in SQLite (non-secret values only; secrets live in the keychain)."""

from __future__ import annotations

import sqlite3
from typing import Literal, cast

KeyType = Literal["free", "paid"]
KEY_TYPES: tuple[KeyType, ...] = ("free", "paid")


class AppSettings:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def get(self, key: str, default: str | None = None) -> str | None:
        row = self._conn.execute("SELECT value FROM app_settings WHERE key = ?", (key,)).fetchone()
        return default if row is None else str(row[0])

    def set(self, key: str, value: str) -> None:
        self._conn.execute(
            "INSERT INTO app_settings(key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )
        self._conn.commit()

    def key_type(self) -> KeyType:
        """The Gemini key type the owner saved. Anything unknown counts as free (the cautious choice)."""
        value = self.get("key_type")
        return cast(KeyType, value) if value in KEY_TYPES else "free"

    def set_key_type(self, value: str) -> None:
        if value not in KEY_TYPES:
            raise ValueError(f"key type must be one of {', '.join(KEY_TYPES)}")
        self.set("key_type", value)
