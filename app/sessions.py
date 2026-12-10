"""Conversation sessions and messages (FR-05) with bounded context loading (section 07)."""

from __future__ import annotations

import sqlite3
from typing import Any

from .db import Database
from .providers.base import ChatMessage
from .util import Clock, iso, new_session_id


def create_session(conn: sqlite3.Connection, clock: Clock) -> str:
    session_id = new_session_id()
    conn.execute("INSERT INTO sessions (id, created_at) VALUES (?, ?)", (session_id, iso(clock())))
    return session_id


def session_exists(conn: sqlite3.Connection, session_id: str) -> bool:
    return conn.execute("SELECT 1 FROM sessions WHERE id = ?", (session_id,)).fetchone() is not None


def add_message(
    conn: sqlite3.Connection,
    *,
    session_id: str,
    role: str,
    content: str,
    source: str | None,
    request_id: str | None,
    clock: Clock,
) -> None:
    conn.execute(
        "INSERT INTO messages (session_id, role, content, source, request_id, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (session_id, role, content, source, request_id, iso(clock())),
    )


def load_history(db: Database, session_id: str, max_messages: int, max_chars: int) -> list[ChatMessage]:
    """Most recent messages, oldest first, bounded by count and total characters.

    The newest message (the current user turn) is always kept.
    """
    with db.read() as conn:
        rows = conn.execute(
            "SELECT role, content FROM messages WHERE session_id = ? ORDER BY id DESC LIMIT ?",
            (session_id, max_messages),
        ).fetchall()
    kept: list[ChatMessage] = []
    total = 0
    for index, row in enumerate(rows):
        size = len(row["content"])
        if index > 0 and total + size > max_chars:
            break
        kept.append(ChatMessage(role=row["role"], content=row["content"]))
        total += size
    kept.reverse()
    return kept


def list_messages(db: Database, session_id: str, limit: int = 500) -> list[dict[str, Any]]:
    with db.read() as conn:
        rows = conn.execute(
            "SELECT id, role, content, source, request_id, created_at FROM messages"
            " WHERE session_id = ? ORDER BY id DESC LIMIT ?",
            (session_id, limit),
        ).fetchall()
    return [dict(row) for row in reversed(rows)]


def delete_session(db: Database, session_id: str) -> int | None:
    """Delete a session and its messages. Returns the number of deleted messages, or None."""
    with db.transaction() as conn:
        if not session_exists(conn, session_id):
            return None
        count = conn.execute(
            "SELECT COUNT(*) AS n FROM messages WHERE session_id = ?", (session_id,)
        ).fetchone()["n"]
        conn.execute("DELETE FROM sessions WHERE id = ?", (session_id,))
        return int(count)
