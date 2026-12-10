"""Explicit memory (FR-04): save_note, list_notes, delete_note (delete requires confirmation)."""

from __future__ import annotations

import sqlite3
from typing import Annotated, Any

from pydantic import Field, StrictInt, field_validator

from .. import i18n
from ..util import iso
from .registry import ToolArgs, ToolContext, ToolError, clean_text
from .tasks import MAX_ID

NoteId = Annotated[StrictInt, Field(ge=1, le=MAX_ID)]


class SaveNoteArgs(ToolArgs):
    text: str = Field(min_length=1, max_length=1000)

    @field_validator("text")
    @classmethod
    def _text(cls, value: str) -> str:
        return clean_text(value, allow_newlines=True)


class ListNotesArgs(ToolArgs):
    pass


class NoteIdArgs(ToolArgs):
    note_id: NoteId


def fetch_notes(conn: sqlite3.Connection, limit: int = 200) -> list[dict[str, Any]]:
    rows = conn.execute("SELECT id, text, created_at FROM notes ORDER BY id LIMIT ?", (limit,)).fetchall()
    return [dict(row) for row in rows]


def save_note(ctx: ToolContext, args: SaveNoteArgs) -> dict[str, Any]:
    cur = ctx.conn.execute(
        "INSERT INTO notes (text, created_at) VALUES (?, ?)", (args.text, iso(ctx.clock()))
    )
    return {"note_id": cur.lastrowid, "text": args.text}


def list_notes(ctx: ToolContext, args: ListNotesArgs) -> dict[str, Any]:
    notes = fetch_notes(ctx.conn)
    return {"notes": notes, "count": len(notes)}


def delete_note(ctx: ToolContext, args: NoteIdArgs) -> dict[str, Any]:
    cur = ctx.conn.execute("DELETE FROM notes WHERE id = ?", (args.note_id,))
    if cur.rowcount != 1:
        raise ToolError("not_found")
    return {"note_id": args.note_id, "status": "deleted"}


def summarize_delete_note(ctx: ToolContext, args: NoteIdArgs, lang: str) -> str:
    row = ctx.conn.execute("SELECT text FROM notes WHERE id = ?", (args.note_id,)).fetchone()
    if row is None:
        raise ToolError("not_found")
    text = row["text"] if len(row["text"]) <= 80 else row["text"][:79] + "…"
    return i18n.t(lang, "summary_delete_note", id=args.note_id, text=text)
