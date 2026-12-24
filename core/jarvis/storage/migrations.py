"""Ordered schema migrations. Never edit a shipped migration; append a new one."""

MIGRATIONS: list[str] = [
    # 0001 - initial data model (spec section 7). Vector tables arrive with Phase 3.
    """
    CREATE TABLE conversations (
        id TEXT PRIMARY KEY,
        started_at TEXT NOT NULL,
        title TEXT,
        summary TEXT
    );
    CREATE TABLE messages (
        id TEXT PRIMARY KEY,
        conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
        role TEXT NOT NULL,
        content_json TEXT NOT NULL,
        model TEXT,
        tokens_in INTEGER DEFAULT 0,
        tokens_out INTEGER DEFAULT 0,
        cost_usd REAL DEFAULT 0,
        created_at TEXT NOT NULL
    );
    CREATE TABLE tool_calls (
        id TEXT PRIMARY KEY,
        message_id TEXT REFERENCES messages(id) ON DELETE SET NULL,
        tool TEXT NOT NULL,
        args_json TEXT NOT NULL,
        risk_tier INTEGER NOT NULL,
        decision TEXT NOT NULL,
        approved_via TEXT,
        untrusted_context INTEGER NOT NULL DEFAULT 0,
        status TEXT NOT NULL,
        result_summary TEXT,
        error TEXT,
        started_at TEXT,
        finished_at TEXT
    );
    CREATE TABLE undo_journal (
        id TEXT PRIMARY KEY,
        tool_call_id TEXT NOT NULL REFERENCES tool_calls(id) ON DELETE CASCADE,
        inverse_action_json TEXT NOT NULL,
        undone_at TEXT
    );
    CREATE TABLE memories (
        id TEXT PRIMARY KEY,
        kind TEXT NOT NULL CHECK (kind IN ('profile', 'episodic', 'knowledge', 'procedural')),
        content TEXT NOT NULL,
        category TEXT,
        confidence REAL DEFAULT 1.0,
        source_message_id TEXT,
        pinned INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        last_used_at TEXT
    );
    CREATE VIRTUAL TABLE memories_fts USING fts5(
        content, category, content='memories', content_rowid='rowid'
    );
    CREATE TRIGGER memories_ai AFTER INSERT ON memories BEGIN
        INSERT INTO memories_fts(rowid, content, category)
        VALUES (new.rowid, new.content, new.category);
    END;
    CREATE TRIGGER memories_ad AFTER DELETE ON memories BEGIN
        INSERT INTO memories_fts(memories_fts, rowid, content, category)
        VALUES ('delete', old.rowid, old.content, old.category);
    END;
    CREATE TRIGGER memories_au AFTER UPDATE ON memories BEGIN
        INSERT INTO memories_fts(memories_fts, rowid, content, category)
        VALUES ('delete', old.rowid, old.content, old.category);
        INSERT INTO memories_fts(rowid, content, category)
        VALUES (new.rowid, new.content, new.category);
    END;
    CREATE TABLE documents (
        id TEXT PRIMARY KEY,
        path TEXT NOT NULL UNIQUE,
        hash TEXT NOT NULL,
        indexed_at TEXT NOT NULL
    );
    CREATE TABLE chunks (
        id TEXT PRIMARY KEY,
        document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
        text TEXT NOT NULL,
        embedding BLOB
    );
    CREATE TABLE permissions (
        id TEXT PRIMARY KEY,
        tool TEXT NOT NULL,
        exact_args_hash TEXT NOT NULL,
        scope TEXT NOT NULL,
        created_at TEXT NOT NULL,
        UNIQUE (tool, exact_args_hash)
    );
    CREATE TABLE reminders (
        id TEXT PRIMARY KEY,
        text TEXT NOT NULL,
        due_at TEXT NOT NULL,
        recurrence TEXT,
        status TEXT NOT NULL DEFAULT 'pending'
    );
    CREATE TABLE routines (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        trigger TEXT NOT NULL,
        steps_json TEXT NOT NULL,
        enabled INTEGER NOT NULL DEFAULT 1
    );
    CREATE TABLE usage_daily (
        date TEXT PRIMARY KEY,
        tokens_in INTEGER NOT NULL DEFAULT 0,
        tokens_out INTEGER NOT NULL DEFAULT 0,
        cost_usd REAL NOT NULL DEFAULT 0
    );
    CREATE INDEX idx_messages_conversation ON messages(conversation_id, created_at);
    CREATE INDEX idx_tool_calls_started ON tool_calls(started_at);
    CREATE INDEX idx_reminders_due ON reminders(status, due_at);
    """,
    # 0002 - brain usage meter (free-tier request counts, paid spend) and small app settings.
    """
    CREATE TABLE brain_usage (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ts TEXT NOT NULL,
        day_pt TEXT NOT NULL,
        day_local TEXT NOT NULL,
        month_local TEXT NOT NULL,
        model TEXT NOT NULL,
        key_type TEXT NOT NULL,
        tokens_in INTEGER NOT NULL DEFAULT 0,
        tokens_cached INTEGER NOT NULL DEFAULT 0,
        tokens_out INTEGER NOT NULL DEFAULT 0,
        cost_usd REAL NOT NULL DEFAULT 0
    );
    CREATE INDEX idx_brain_usage_model_day ON brain_usage(model, day_pt);
    CREATE INDEX idx_brain_usage_month ON brain_usage(month_local);
    CREATE TABLE app_settings (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    );
    """,
    # 0003 - undo per request, readable always-allow rules, web searches in the usage meter.
    """
    ALTER TABLE tool_calls ADD COLUMN request_id TEXT;
    CREATE INDEX idx_tool_calls_request ON tool_calls(request_id);
    ALTER TABLE permissions ADD COLUMN summary TEXT;
    ALTER TABLE brain_usage ADD COLUMN searches INTEGER NOT NULL DEFAULT 0;
    """,
]
