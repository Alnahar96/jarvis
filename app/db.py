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


_V4_SCHEMA = """
    CREATE TABLE authorized_folders (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        label TEXT NOT NULL UNIQUE,
        path TEXT NOT NULL UNIQUE,
        access TEXT NOT NULL CHECK (access IN ('read', 'readwrite')),
        external_ai INTEGER NOT NULL DEFAULT 0,
        index_enabled INTEGER NOT NULL DEFAULT 1,
        managed INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        last_indexed_at TEXT
    );
    CREATE TABLE permission_scopes (
        scope TEXT PRIMARY KEY,
        mode TEXT NOT NULL CHECK (mode IN ('off', 'ask', 'allow')),
        updated_at TEXT NOT NULL
    );
    CREATE TABLE runs (
        id TEXT PRIMARY KEY,
        session_id TEXT,
        request_id TEXT,
        state TEXT NOT NULL CHECK (state IN ('pending', 'planning', 'awaiting_approval', 'executing',
            'verifying', 'completed', 'failed', 'cancelled')),
        goal TEXT NOT NULL,
        plan_json TEXT,
        input_mode TEXT,
        language TEXT,
        error_code TEXT,
        action_count INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        finished_at TEXT
    );
    CREATE INDEX idx_runs_session ON runs(session_id, created_at);
    CREATE TABLE run_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
        ts TEXT NOT NULL,
        kind TEXT NOT NULL,
        state TEXT,
        agent TEXT,
        tool TEXT,
        status TEXT,
        detail TEXT
    );
    CREATE INDEX idx_run_events_run ON run_events(run_id, id);
    CREATE TABLE documents (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        folder_id INTEGER NOT NULL REFERENCES authorized_folders(id) ON DELETE CASCADE,
        rel_path TEXT NOT NULL,
        name TEXT NOT NULL,
        ext TEXT NOT NULL,
        kind TEXT NOT NULL,
        size INTEGER NOT NULL,
        mtime REAL NOT NULL,
        sha256 TEXT,
        status TEXT NOT NULL CHECK (status IN ('indexed', 'metadata', 'error')),
        error TEXT,
        title TEXT,
        language TEXT,
        pages INTEGER,
        ocr_used INTEGER NOT NULL DEFAULT 0,
        injection_flag INTEGER NOT NULL DEFAULT 0,
        meta_json TEXT,
        indexed_at TEXT NOT NULL,
        UNIQUE (folder_id, rel_path)
    );
    CREATE INDEX idx_documents_sha ON documents(sha256);
    CREATE INDEX idx_documents_name ON documents(name);
    CREATE TABLE doc_chunks (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        document_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
        ord INTEGER NOT NULL,
        page INTEGER,
        section TEXT,
        kind TEXT NOT NULL DEFAULT 'text',
        text TEXT NOT NULL,
        search_text TEXT NOT NULL,
        embedding TEXT
    );
    CREATE INDEX idx_doc_chunks_doc ON doc_chunks(document_id, ord);
    CREATE TABLE doc_summaries (
        document_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
        sha256 TEXT NOT NULL,
        method TEXT NOT NULL,
        language TEXT NOT NULL,
        text TEXT NOT NULL,
        created_at TEXT NOT NULL,
        PRIMARY KEY (document_id, method, language)
    );
    CREATE TABLE file_operations (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        batch_id TEXT NOT NULL,
        run_id TEXT,
        op TEXT NOT NULL,
        src TEXT,
        dst TEXT,
        status TEXT NOT NULL CHECK (status IN ('done', 'failed', 'undone', 'skipped')),
        undo_json TEXT,
        error TEXT,
        sha256 TEXT,
        created_at TEXT NOT NULL
    );
    CREATE INDEX idx_file_ops_batch ON file_operations(batch_id);
    CREATE TABLE screenshots (
        id TEXT PRIMARY KEY,
        created_at TEXT NOT NULL,
        expires_at TEXT NOT NULL,
        target TEXT NOT NULL,
        width INTEGER,
        height INTEGER,
        window_title TEXT,
        app TEXT,
        file_name TEXT,
        ocr_text TEXT,
        redactions INTEGER NOT NULL DEFAULT 0,
        sent_external INTEGER NOT NULL DEFAULT 0,
        run_id TEXT
    );
    CREATE TABLE web_sources (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        run_id TEXT,
        url TEXT NOT NULL,
        final_url TEXT,
        title TEXT,
        retrieved_at TEXT NOT NULL,
        http_status INTEGER,
        content_type TEXT,
        sha256 TEXT,
        excerpt TEXT,
        injection_flag INTEGER NOT NULL DEFAULT 0,
        via TEXT
    );
    CREATE INDEX idx_web_sources_run ON web_sources(run_id);
    ALTER TABLE pending_actions ADD COLUMN run_id TEXT;
    ALTER TABLE pending_actions ADD COLUMN preview_json TEXT
"""

_DOC_FTS = [
    "CREATE VIRTUAL TABLE doc_chunks_fts USING fts5(search_text, content='doc_chunks', content_rowid='id',"
    " tokenize='unicode61')",
    "CREATE TRIGGER doc_chunks_ai AFTER INSERT ON doc_chunks BEGIN"
    " INSERT INTO doc_chunks_fts(rowid, search_text) VALUES (new.id, new.search_text); END",
    "CREATE TRIGGER doc_chunks_ad AFTER DELETE ON doc_chunks BEGIN"
    " INSERT INTO doc_chunks_fts(doc_chunks_fts, rowid, search_text) VALUES ('delete', old.id, old.search_text);"
    " END",
]


def _migration_v4(conn: sqlite3.Connection) -> None:
    for stmt in _statements(_V4_SCHEMA):
        conn.execute(stmt)
    conn.execute("SAVEPOINT docfts")
    try:
        for stmt in _DOC_FTS:
            conn.execute(stmt)
        conn.execute("RELEASE SAVEPOINT docfts")
    except sqlite3.OperationalError:  # SQLite without FTS5: LIKE search fallback
        conn.execute("ROLLBACK TO SAVEPOINT docfts")
        conn.execute("RELEASE SAVEPOINT docfts")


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

_RUN_COLUMNS = ("id, session_id, request_id, state, goal, plan_json, input_mode, language, error_code, action_count,"
                " created_at, updated_at, finished_at")


def _migration_v5(conn: sqlite3.Connection) -> None:
    """0.4: resumable runs ('paused' state + persisted engine state and report), approval results, per-tool
    permissions, watched folders, document vectors, web source dates/verification. Existing rows are kept."""
    # The runs table carries a CHECK on its state; SQLite needs a rebuild to extend it. Dropping the old table
    # cascades to run_events, so the timeline is copied aside and restored afterwards.
    conn.execute("CREATE TEMP TABLE _keep_run_events AS SELECT * FROM run_events")
    conn.execute(
        "CREATE TABLE runs_v5 ("
        " id TEXT PRIMARY KEY, session_id TEXT, request_id TEXT,"
        " state TEXT NOT NULL CHECK (state IN ('pending', 'planning', 'awaiting_approval', 'executing',"
        "  'verifying', 'paused', 'completed', 'failed', 'cancelled')),"
        " goal TEXT NOT NULL, plan_json TEXT, input_mode TEXT, language TEXT, error_code TEXT,"
        " action_count INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,"
        " finished_at TEXT, engine_json TEXT, report_json TEXT, pause_requested INTEGER NOT NULL DEFAULT 0,"
        " paused_reason TEXT, resume_count INTEGER NOT NULL DEFAULT 0, provider_calls INTEGER NOT NULL DEFAULT 0,"
        " tokens INTEGER NOT NULL DEFAULT 0, rounds INTEGER NOT NULL DEFAULT 0)")
    conn.execute(f"INSERT INTO runs_v5 ({_RUN_COLUMNS}) SELECT {_RUN_COLUMNS} FROM runs")
    conn.execute("DROP TABLE runs")
    conn.execute("ALTER TABLE runs_v5 RENAME TO runs")
    conn.execute("CREATE INDEX idx_runs_session ON runs(session_id, created_at)")
    conn.execute("CREATE INDEX idx_runs_state ON runs(state)")
    conn.execute("DELETE FROM run_events")
    conn.execute("INSERT INTO run_events SELECT * FROM _keep_run_events")
    conn.execute("DROP TABLE _keep_run_events")
    for stmt in _statements(_V5_SCHEMA):
        conn.execute(stmt)


_V5_SCHEMA = """
    ALTER TABLE pending_actions ADD COLUMN action_status TEXT;
    ALTER TABLE pending_actions ADD COLUMN result_json TEXT;
    ALTER TABLE pending_actions ADD COLUMN error_code TEXT;
    CREATE INDEX idx_pending_run ON pending_actions(run_id);
    CREATE TABLE tool_permissions (
        tool TEXT PRIMARY KEY,
        mode TEXT NOT NULL CHECK (mode IN ('ask', 'off')),
        updated_at TEXT NOT NULL
    );
    ALTER TABLE authorized_folders ADD COLUMN watch INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE authorized_folders ADD COLUMN last_scan_at TEXT;
    CREATE TABLE doc_vectors (
        chunk_id INTEGER PRIMARY KEY REFERENCES doc_chunks(id) ON DELETE CASCADE,
        model TEXT NOT NULL,
        vector BLOB NOT NULL
    );
    ALTER TABLE web_sources ADD COLUMN published_at TEXT;
    ALTER TABLE web_sources ADD COLUMN verification_json TEXT
"""


_RUN_COLUMNS_V5 = _RUN_COLUMNS + (", engine_json, report_json, pause_requested, paused_reason, resume_count,"
                                  " provider_calls, tokens, rounds")


def _migration_v6(conn: sqlite3.Connection) -> None:
    """0.5: 'stopping' state (cancellation requested, not yet confirmed), objective-level outcomes, durable
    operation identifiers and a write-ahead log of side effects for crash reconciliation. Existing rows kept."""
    conn.execute("CREATE TEMP TABLE _keep_run_events AS SELECT * FROM run_events")
    conn.execute(
        "CREATE TABLE runs_v6 ("
        " id TEXT PRIMARY KEY, session_id TEXT, request_id TEXT,"
        " state TEXT NOT NULL CHECK (state IN ('pending', 'planning', 'awaiting_approval', 'executing',"
        "  'verifying', 'paused', 'stopping', 'completed', 'failed', 'cancelled')),"
        " goal TEXT NOT NULL, plan_json TEXT, input_mode TEXT, language TEXT, error_code TEXT,"
        " action_count INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,"
        " finished_at TEXT, engine_json TEXT, report_json TEXT, pause_requested INTEGER NOT NULL DEFAULT 0,"
        " paused_reason TEXT, resume_count INTEGER NOT NULL DEFAULT 0, provider_calls INTEGER NOT NULL DEFAULT 0,"
        " tokens INTEGER NOT NULL DEFAULT 0, rounds INTEGER NOT NULL DEFAULT 0,"
        " outcome TEXT, outcome_json TEXT, cancel_requested_at TEXT, cancel_confirmed_at TEXT)")
    conn.execute(f"INSERT INTO runs_v6 ({_RUN_COLUMNS_V5}) SELECT {_RUN_COLUMNS_V5} FROM runs")
    conn.execute("DROP TABLE runs")
    conn.execute("ALTER TABLE runs_v6 RENAME TO runs")
    conn.execute("CREATE INDEX idx_runs_session ON runs(session_id, created_at)")
    conn.execute("CREATE INDEX idx_runs_state ON runs(state)")
    conn.execute("DELETE FROM run_events")
    conn.execute("INSERT INTO run_events SELECT * FROM _keep_run_events")
    conn.execute("DROP TABLE _keep_run_events")
    # Outcomes of runs that finished before 0.5 are not re-derived: they stay NULL (shown as "not assessed").
    for stmt in _statements(_V6_SCHEMA):
        conn.execute(stmt)


_V6_SCHEMA = """
    CREATE TABLE operations (
        op_id TEXT PRIMARY KEY,
        run_id TEXT,
        approval_id TEXT,
        tool TEXT NOT NULL,
        signature TEXT,
        mutating INTEGER NOT NULL DEFAULT 0,
        status TEXT NOT NULL CHECK (status IN ('started', 'succeeded', 'failed', 'cancelled', 'interrupted')),
        outcome TEXT CHECK (outcome IN ('done', 'not_done', 'partial', 'unknown')),
        result_json TEXT,
        error_code TEXT,
        started_at TEXT NOT NULL,
        finished_at TEXT,
        reconciliation_json TEXT
    );
    CREATE INDEX idx_operations_run ON operations(run_id);
    CREATE INDEX idx_operations_status ON operations(status);
    CREATE TABLE effect_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        op_id TEXT,
        kind TEXT NOT NULL,
        intent_json TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('intent', 'done', 'failed', 'blocked', 'reconciled_done',
                                                 'reconciled_not_done', 'unknown')),
        created_at TEXT NOT NULL,
        finished_at TEXT
    );
    CREATE INDEX idx_effect_log_op ON effect_log(op_id);
    CREATE INDEX idx_effect_log_status ON effect_log(status);
    ALTER TABLE authorized_folders ADD COLUMN trusted_code INTEGER NOT NULL DEFAULT 0
"""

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
    # v4 - 0.3: authorized folders, permission scopes, runs, documents, file journal, screenshots, web sources
    _migration_v4,
    # v5 - 0.4: resumable runs, approval results, per-tool permissions, watched folders, vectors, source dates
    _migration_v5,
    # v6 - 0.5: 'stopping' state, run outcomes, operation identifiers and side-effect write-ahead log
    _migration_v6,
    # v7 - release 0.5.1: operation identity (affected resources, normalized arguments), how an uncertain
    # operation was settled, and why an approval was requested (fresh authorization after an interruption)
    """
    ALTER TABLE operations ADD COLUMN identity TEXT;
    ALTER TABLE operations ADD COLUMN resources_json TEXT;
    ALTER TABLE operations ADD COLUMN resolved_by TEXT;
    ALTER TABLE pending_actions ADD COLUMN reason TEXT;
    CREATE INDEX idx_operations_outcome ON operations(outcome)
    """,
    # v8 - release 0.7.0: inbound webhook events, workflow engine (definitions, runs, tasks, log)
    """
    CREATE TABLE webhook_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        hook_id TEXT NOT NULL,
        hook_name TEXT NOT NULL,
        received_at TEXT NOT NULL,
        headers_json TEXT NOT NULL DEFAULT '{}',
        body TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT 'new'
    );
    CREATE INDEX idx_webhook_events_hook ON webhook_events(hook_id, id);
    CREATE TABLE workflows (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        definition_json TEXT NOT NULL,
        trigger_json TEXT NOT NULL DEFAULT '{"type": "manual"}',
        enabled INTEGER NOT NULL DEFAULT 1,
        next_run_at TEXT,
        last_run_at TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    CREATE TABLE workflow_runs (
        id TEXT PRIMARY KEY,
        workflow_id TEXT,
        name TEXT NOT NULL,
        status TEXT NOT NULL,
        trigger TEXT NOT NULL DEFAULT 'manual',
        definition_json TEXT NOT NULL,
        budget_json TEXT NOT NULL DEFAULT '{}',
        usage_json TEXT NOT NULL DEFAULT '{}',
        error TEXT,
        created_at TEXT NOT NULL,
        started_at TEXT,
        finished_at TEXT
    );
    CREATE INDEX idx_workflow_runs_status ON workflow_runs(status, created_at);
    CREATE TABLE workflow_tasks (
        run_id TEXT NOT NULL REFERENCES workflow_runs(id) ON DELETE CASCADE,
        task_id TEXT NOT NULL,
        name TEXT NOT NULL,
        kind TEXT NOT NULL,
        spec_json TEXT NOT NULL,
        depends_json TEXT NOT NULL DEFAULT '[]',
        status TEXT NOT NULL DEFAULT 'pending',
        attempts INTEGER NOT NULL DEFAULT 0,
        result_json TEXT,
        error TEXT,
        approval_id TEXT,
        started_at TEXT,
        finished_at TEXT,
        PRIMARY KEY (run_id, task_id)
    );
    CREATE TABLE workflow_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        run_id TEXT NOT NULL REFERENCES workflow_runs(id) ON DELETE CASCADE,
        task_id TEXT,
        at TEXT NOT NULL,
        level TEXT NOT NULL DEFAULT 'info',
        message TEXT NOT NULL
    );
    CREATE INDEX idx_workflow_log_run ON workflow_log(run_id, id)
    """,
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
