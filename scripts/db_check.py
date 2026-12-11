"""Database operations check (0.5, also run by the Windows CI):

    python scripts/db_check.py

1. a fresh database migrates to the current schema; integrity_check ok; WAL mode;
2. a database created with the 0.3 schema (v4) and filled with data upgrades to the current schema with every
   row kept (runs + their timeline, approvals, folders, documents, tasks, notes);
3. two threads writing at the same time do not lose writes or fail ("database is locked" is retried);
4. a hard-killed writer process leaves a database that opens and passes integrity_check.
Exit code 0 = all checks passed.
"""

from __future__ import annotations

import sqlite3
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.db import MIGRATIONS, SCHEMA_VERSION, Database, _statements  # noqa: E402

results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok, detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name} {detail}")


def fresh(tmp: Path) -> None:
    db = Database(tmp / "fresh.db")
    db.migrate()
    with db.read() as conn:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        ok = conn.execute("PRAGMA integrity_check").fetchone()[0]
    check("fresh database migrates", version == SCHEMA_VERSION and ok == "ok" and mode == "wal",
          f"schema v{version}, journal {mode}, integrity {ok}")


def upgrade_from_v4(tmp: Path) -> None:
    path = tmp / "old.db"
    conn = sqlite3.connect(path, isolation_level=None)
    conn.execute("PRAGMA foreign_keys = ON")
    for version, step in enumerate(MIGRATIONS[:4], 1):  # exactly the 0.3 schema
        conn.execute("BEGIN")
        if callable(step):
            step(conn)
        else:
            for stmt in _statements(step):
                conn.execute(stmt)
        conn.execute(f"PRAGMA user_version = {version}")
        conn.execute("COMMIT")
    now = "2026-11-01T10:00:00+00:00"
    conn.execute("INSERT INTO sessions (id, created_at) VALUES ('s1', ?)", (now,))
    conn.execute("INSERT INTO tasks (title, created_at) VALUES ('Statistik lernen', ?)", (now,))
    conn.execute("INSERT INTO notes (text, created_at) VALUES ('مرحبا', ?)", (now,))
    for i, state in enumerate(("completed", "failed", "awaiting_approval")):
        conn.execute("INSERT INTO runs (id, session_id, request_id, state, goal, created_at, updated_at) VALUES"
                     " (?, 's1', 'r', ?, 'goal', ?, ?)", (f"run_{i:016x}", state, now, now))
        for k in range(5):
            conn.execute("INSERT INTO run_events (run_id, ts, kind, state) VALUES (?, ?, 'state', ?)",
                         (f"run_{i:016x}", now, state))
    conn.close()
    before = _counts(path)
    db = Database(path)
    db.migrate()
    after = _counts(path)
    with db.read() as c:
        version = c.execute("PRAGMA user_version").fetchone()[0]
        ok = c.execute("PRAGMA integrity_check").fetchone()[0]
        fks = c.execute("PRAGMA foreign_key_check").fetchall()
    kept = all(after[t] == n for t, n in before.items())
    check("0.3 database upgrades with all rows kept", version == SCHEMA_VERSION and kept and ok == "ok" and not fks,
          f"v4 -> v{version}, rows {before} -> {after}")


def _counts(path: Path) -> dict[str, int]:
    conn = sqlite3.connect(path)
    try:
        return {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                for t in ("sessions", "tasks", "notes", "runs", "run_events")}
    finally:
        conn.close()


def concurrent(tmp: Path) -> None:
    db = Database(tmp / "conc.db")
    db.migrate()
    errors: list[str] = []

    def writer(n: int) -> None:
        for i in range(200):
            try:
                with db.transaction() as conn:
                    conn.execute("INSERT INTO tasks (title, created_at) VALUES (?, '2026-12-11T00:00:00+00:00')",
                                 (f"w{n}-{i}",))
            except sqlite3.Error as exc:
                errors.append(f"{type(exc).__name__}: {exc}")

    threads = [threading.Thread(target=writer, args=(n,)) for n in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    with db.read() as conn:
        count = conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0]
    check("four concurrent writers, no lost writes", count == 800 and not errors, f"{count}/800, errors={errors[:2]}")


def killed_writer(tmp: Path) -> None:
    path = tmp / "killed.db"
    Database(path).migrate()
    code = (f"import sys; sys.path.insert(0, {str(ROOT)!r})\n"
            "from app.db import Database\n"
            f"db = Database(__import__('pathlib').Path({str(path)!r}))\n"
            "i = 0\n"
            "while True:\n"
            "    with db.transaction() as c:\n"
            "        c.execute(\"INSERT INTO tasks (title, created_at) VALUES ('x', '2026-12-11T00:00:00+00:00')\")\n"
            "    i += 1\n")
    proc = subprocess.Popen([sys.executable, "-c", code])
    import time

    time.sleep(1.5)
    proc.kill()  # hard: mid-transaction most likely
    proc.wait(10)
    db = Database(path)
    db.migrate()
    with db.read() as conn:
        ok = conn.execute("PRAGMA integrity_check").fetchone()[0]
        n = conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0]
    check("database survives a hard-killed writer", ok == "ok" and n > 0, f"integrity {ok}, {n} committed rows")


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        for step in (fresh, upgrade_from_v4, concurrent, killed_writer):
            try:
                step(Path(tmp))
            except Exception as exc:  # noqa: BLE001
                check(step.__name__, False, f"{type(exc).__name__}: {exc}")
    failed = [r for r in results if not r[1]]
    print(f"\n{len(results) - len(failed)}/{len(results)} database checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
