from __future__ import annotations

import json
from pathlib import Path

import pytest

from jarvis import secrets
from jarvis.config import JarvisConfig, load_config
from jarvis.main import write_session_file
from jarvis.orchestrator.state import AssistantState as S
from jarvis.orchestrator.state import InvalidTransition, StateMachine
from jarvis.safety.redact import MASK, redact
from jarvis.storage.db import open_database, schema_version
from jarvis.storage.migrations import MIGRATIONS


def test_config_defaults_and_toml(tmp_path: Path) -> None:
    assert load_config(tmp_path / "missing.toml").models.default == "gemini-3.5-flash-lite"
    cfg_file = tmp_path / "config.toml"
    cfg_file.write_text('[budget]\nmonthly_usd = 15.5\n[models]\nfast = "x"\n', encoding="utf-8")
    cfg = load_config(cfg_file)
    assert cfg.budget.monthly_usd == 15.5 and cfg.models.fast == "x"


def test_server_refuses_non_loopback() -> None:
    with pytest.raises(ValueError):
        JarvisConfig.model_validate({"server": {"host": "0.0.0.0"}})


def test_secrets_roundtrip() -> None:
    assert not secrets.has_secret("x")
    secrets.set_secret("x", " value ")
    assert secrets.get_secret("x") == "value"
    secrets.delete_secret("x")
    secrets.delete_secret("x")  # idempotent
    assert secrets.get_secret("x") is None
    with pytest.raises(ValueError):
        secrets.set_secret("x", "  ")


def test_migrations_apply_and_are_idempotent(tmp_path: Path) -> None:
    db = tmp_path / "j.db"
    conn = open_database(db)
    assert schema_version(conn) == len(MIGRATIONS)
    conn.close()
    conn = open_database(db)  # second run applies nothing
    assert schema_version(conn) == len(MIGRATIONS)
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    for name in ["conversations", "messages", "tool_calls", "undo_journal", "memories",
                 "documents", "chunks", "permissions", "reminders", "routines", "usage_daily"]:
        assert name in tables


def test_memory_fts_tracks_inserts_and_deletes(tmp_path: Path) -> None:
    conn = open_database(tmp_path / "j.db")
    conn.execute("INSERT INTO memories(id, kind, content, category, created_at, updated_at) "
                 "VALUES ('m1', 'profile', 'prefers meetings after 11 am', 'schedule', 'n', 'n')")
    hits = conn.execute("SELECT rowid FROM memories_fts WHERE memories_fts MATCH 'meetings'")
    assert len(hits.fetchall()) == 1
    conn.execute("DELETE FROM memories WHERE id='m1'")
    hits = conn.execute("SELECT rowid FROM memories_fts WHERE memories_fts MATCH 'meetings'")
    assert hits.fetchall() == []


def test_session_file(tmp_path: Path) -> None:
    path = write_session_file(tmp_path, JarvisConfig(), "tok")
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["token"] == "tok" and data["host"] == "127.0.0.1"


def test_state_machine() -> None:
    seen: list[tuple[S, S]] = []
    m = StateMachine(on_change=lambda a, b: seen.append((a, b)))
    m.transition(S.THINKING)
    m.transition(S.ACTING)
    m.transition(S.AWAITING_APPROVAL)
    m.transition(S.CANCELLED)  # allowed from any state
    m.transition(S.IDLE)
    assert seen[-1] == (S.CANCELLED, S.IDLE)
    with pytest.raises(InvalidTransition):
        m.transition(S.SPEAKING)


def test_redaction() -> None:
    out = redact({"api_key": "abc", "msg": "key sk-ant-api03-ABCDEFGHIJ end", "n": 1})
    assert out["api_key"] == MASK and "sk-ant" not in out["msg"] and out["n"] == 1


def test_redaction_masks_written_out_secrets() -> None:
    from jarvis.safety.redact import redact_text

    assert redact_text("my password=hunter2 ok") == f"my password={MASK} ok"
    assert redact_text('API_KEY: "abc123xyz"') == f"API_KEY: {MASK}"
    assert redact_text("set token = t0k3n, then go") == f"set token = {MASK}, then go"
    assert redact_text('{"github_token": "ghx"}') == f'{{"github_token": {MASK}}}'
    assert redact_text("the token count was high") == "the token count was high"
