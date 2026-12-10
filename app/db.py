"""SQLite schema, migrations (PRAGMA user_version) and explicit transactions."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

_MEMORY_SCHEMA = """
    CREATE TABLE memories (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        category TEXT NOT NULL CHECK (category IN
            ('conversation', 'preference', 'semantic', 'episodic', 'project', 'task')),
        content TEXT NOT NULL,
        search_text TEXT NOT NULL,
        content_hash TEXT NOT NULL,
        provenance TEXT NOT NULL CHECK (provenance IN ('user_explicit', 'user_confirmed',
            'conversation_summary', 'system_action', 'model_suggested', 'migrated_note')),
        source_ref TEXT,
        note_id INTEGER REFERENCES notes(id) ON DELETE CASCADE,
        session_id TEXT REFERENCES sessions(id) ON DELETE CASCADE,
        importance REAL NOT NULL DEFAULT 0.5 CHECK (importance BETWEEN 0 AND 1),
        sensitive INTEGER NOT NULL DEFAULT 0,
        sensitivity TEXT,
        allow_external INTEGER NOT NULL DEFAULT 0,
        embedding TEXT,
        embedding_model TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        last_accessed_at TEXT,
        access_count INTEGER NOT NULL DEFAULT 0,
        expires_at TEXT
    );
    CREATE INDEX idx_memories_category ON memories(category);
    CREATE INDEX idx_memories_hash ON memories(content_hash);
    CREATE INDEX idx_memories_note ON memories(note_id);
    CREATE INDEX idx_memories_session ON memories(session_id)
"""

_MEMORY_FTS = [
    "CREATE VIRTUAL TABLE memories_fts USING fts5(search_text, content='memories', content_rowid='id',"
    " tokenize='unicode61')",
    "CREATE TRIGGER memories_ai AFTER INSERT ON memories BEGIN"
    " INSERT INTO memories_fts(rowid, search_text) VALUES (new.id, new.search_text); END",
    "CREATE TRIGGER memories_ad AFTER DELETE ON memories BEGIN"
    " INSERT INTO memories_fts(memories_fts, rowid, search_text) VALUES ('delete', old.id, old.search_text); END",
    "CREATE TRIGGER memories_au AFTER UPDATE OF search_text ON memories BEGIN"
    " INSERT INTO memories_fts(memories_fts, rowid, search_text) VALUES ('delete', old.id, old.search_text);"
    " INSERT INTO memories_fts(rowid, search_text) VALUES (new.id, new.search_text); END",
]


def _migration_v3_memory(conn: sqlite3.Connection) -> None:
    """Phase 3: memories table, FTS5 index (if this SQLite build has FTS5), existing notes migrated."""
    for stmt in _statements(_MEMORY_SCHEMA):
        conn.execute(stmt)
    conn.execute("SAVEPOINT fts")
    try:
        for stmt in _MEMORY_FTS:
            conn.execute(stmt)
        conn.execute("RELEASE SAVEPOINT fts")
    except sqlite3.OperationalError:  # e.g. "no such module: fts5" -> LIKE-based fallback search
        conn.execute("ROLLBACK TO SAVEPOINT fts")
        conn.execute("RELEASE SAVEPOINT fts")
    from .memory.store import MemoryRefused, guess_category, insert_memory

    now = datetime.now(timezone.utc)
    for note in conn.execute("SELECT id, text FROM notes ORDER BY id").fetchall():
        try:
            insert_memory(conn, now=now, content=note[1], category=guess_category(note[1]),
                          provenance="migrated_note", note_id=note[0], source_ref=f"note:{note[0]}",
                          consent=True, allow_external=False, dedupe=False)
        except MemoryRefused:
            continue  # a note that looks like a credential is not copied into memory


# Each entry is one migration (SQL script or callable). Never edit a released migration; append a new one.
MIGRATIONS: list[str | Callable[[sqlite3.Connection], None]] = [
    # v1 - release 0.1
    """
    CREATE TABLE sessions (
        id TEXT PRIMARY KEY,
        created_at TEXT NOT NULL
    );
    CREATE TABLE messages (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
        role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
        content TEXT NOT NULL,
        source TEXT,
        request_id TEXT,
        created_at TEXT NOT NULL
    );
    CREATE INDEX idx_messages_session ON messages(session_id, id);
    CREATE TABLE tasks (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        title TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'done')),
        due_at TEXT,
        created_at TEXT NOT NULL,
        completed_at TEXT
    );
    CREATE INDEX idx_tasks_status ON tasks(status);
    CREATE TABLE notes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        text TEXT NOT NULL,
        created_at TEXT NOT NULL
    );
    CREATE TABLE audit_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        request_id TEXT,
        event_type TEXT NOT NULL,
        tool TEXT,
        status TEXT NOT NULL,
        provider TEXT,
        external INTEGER NOT NULL DEFAULT 0,
        timestamp TEXT NOT NULL,
        error_code TEXT
    );
    CREATE INDEX idx_audit_request ON audit_events(request_id);
    CREATE INDEX idx_audit_type ON audit_events(event_type);
    CREATE TABLE idempotency_keys (
        key TEXT PRIMARY KEY,
        request_hash TEXT NOT NULL,
        result TEXT NOT NULL,
        created_at TEXT NOT NULL
    );
    CREATE TABLE pending_actions (
        id TEXT PRIMARY KEY,
        session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
        request_id TEXT NOT NULL,
        tool TEXT NOT NULL,
        args_json TEXT NOT NULL,
        args_hash TEXT NOT NULL,
        summary TEXT NOT NULL,
        lang TEXT NOT NULL DEFAULT 'en',
        status TEXT NOT NULL CHECK (status IN ('pending', 'approved', 'rejected', 'expired')),
        created_at TEXT NOT NULL,
        expires_at TEXT NOT NULL,
        decided_at TEXT
    );
    CREATE INDEX idx_pending_session ON pending_actions(session_id);
    CREATE TABLE usage_daily (
        day TEXT PRIMARY KEY,
        requests INTEGER NOT NULL DEFAULT 0,
        input_tokens INTEGER NOT NULL DEFAULT 0,
        output_tokens INTEGER NOT NULL DEFAULT 0
    );
    """,
    # v2 - release 0.2 / Phase 1.1: runtime settings, per-call usage + cost, audit agent columns
    """
    CREATE TABLE app_settings (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    CREATE TABLE usage_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        timestamp TEXT NOT NULL,
        day TEXT NOT NULL,
        request_id TEXT,
        provider TEXT NOT NULL,
        model TEXT,
        purpose TEXT NOT NULL,
        input_tokens INTEGER NOT NULL DEFAULT 0,
        output_tokens INTEGER NOT NULL DEFAULT 0,
        list_cost_usd REAL,
        billed_cost_usd REAL,
        billable INTEGER NOT NULL DEFAULT 0
    );
    CREATE INDEX idx_usage_events_day ON usage_events(day);
    ALTER TABLE usage_daily ADD COLUMN billed_cost_usd REAL NOT NULL DEFAULT 0;
    ALTER TABLE audit_events ADD COLUMN agent TEXT;
    ALTER TABLE audit_events ADD COLUMN item_count INTEGER;
    """,
    # v3 - Phase 3: advanced memory
    _migration_v3_memory,
]

SCHEMA_VERSION = len(MIGRATIONS)


def _statements(script: str) -> list[str]:
    return [stmt.strip() for stmt in script.split(";") if stmt.strip()]


class Database:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def connect(self) -> sqlite3.Connection:
        # isolation_level=None: we issue BEGIN/COMMIT explicitly.
        conn = sqlite3.connect(self.path, timeout=5.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 5000")
        return conn

    @contextmanager
    def transaction(self, *, immediate: bool = True) -> Iterator[sqlite3.Connection]:
        conn = self.connect()
        try:
            conn.execute("BEGIN IMMEDIATE" if immediate else "BEGIN")
            try:
                yield conn
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            conn.execute("COMMIT")
        finally:
            conn.close()

    @contextmanager
    def read(self) -> Iterator[sqlite3.Connection]:
        conn = self.connect()
        try:
            yield conn
        finally:
            conn.close()

    def schema_version(self) -> int:
        with self.read() as conn:
            return int(conn.execute("PRAGMA user_version").fetchone()[0])

    def migrate(self) -> int:
        """Apply pending migrations. Never drops or silently rewrites existing data."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = self.connect()
        try:
            conn.execute("PRAGMA journal_mode = WAL")
            current = int(conn.execute("PRAGMA user_version").fetchone()[0])
            if current > SCHEMA_VERSION:
                raise RuntimeError(
                    f"Database schema v{current} is newer than this application (v{SCHEMA_VERSION})."
                )
            for version in range(current + 1, SCHEMA_VERSION + 1):
                conn.execute("BEGIN IMMEDIATE")
                try:
                    step = MIGRATIONS[version - 1]
                    if callable(step):
                        step(conn)
                    else:
                        for stmt in _statements(step):
                            conn.execute(stmt)
                    conn.execute(f"PRAGMA user_version = {int(version)}")
                except BaseException:
                    conn.execute("ROLLBACK")
                    raise
                conn.execute("COMMIT")
            return SCHEMA_VERSION
        finally:
            conn.close()

    def ping(self) -> bool:
        try:
            with self.read() as conn:
                conn.execute("SELECT 1").fetchone()
            return True
        except sqlite3.Error:
            return False
