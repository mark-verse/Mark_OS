from __future__ import annotations

import pytest

from jarvis.storage.db import open_database, schema_version
from jarvis.storage.migrations import MIGRATIONS
from jarvis.storage.settings import AppSettings


def test_migration_2_creates_tables() -> None:
    conn = open_database(":memory:")
    assert len(MIGRATIONS) >= 2 and schema_version(conn) == len(MIGRATIONS)
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"brain_usage", "app_settings"} <= names
    columns = {r["name"] for r in conn.execute("PRAGMA table_info(brain_usage)")}
    assert {"id", "ts", "day_pt", "day_local", "month_local", "model", "key_type",
            "tokens_in", "tokens_cached", "tokens_out", "cost_usd"} <= columns  # later migrations add more


def test_settings_roundtrip() -> None:
    s = AppSettings(open_database(":memory:"))
    assert s.get("missing") is None
    assert s.get("missing", "x") == "x"
    s.set("a", "1")
    s.set("a", "2")
    assert s.get("a") == "2"


def test_key_type_defaults_to_free_and_persists() -> None:
    conn = open_database(":memory:")
    assert AppSettings(conn).key_type() == "free"
    AppSettings(conn).set_key_type("paid")
    assert AppSettings(conn).key_type() == "paid"


def test_set_key_type_rejects_unknown() -> None:
    settings = AppSettings(open_database(":memory:"))
    with pytest.raises(ValueError):
        settings.set_key_type("gold")
    assert settings.get("key_type") is None


def test_corrupt_key_type_reads_as_free() -> None:
    conn = open_database(":memory:")
    AppSettings(conn).set("key_type", "weird")
    assert AppSettings(conn).key_type() == "free"
