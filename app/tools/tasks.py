"""Local task tools (FR-03): create_task, list_tasks, complete_task."""

from __future__ import annotations

import sqlite3
from datetime import datetime
from typing import Annotated, Any, Literal
from zoneinfo import ZoneInfo

from pydantic import Field, StrictInt, field_validator

from ..util import iso
from .registry import ToolArgs, ToolContext, ToolError, clean_text

MAX_ID = 2_147_483_647
TaskId = Annotated[StrictInt, Field(ge=1, le=MAX_ID)]


class CreateTaskArgs(ToolArgs):
    title: str = Field(min_length=1, max_length=200)
    due_at: datetime | None = None

    @field_validator("title")
    @classmethod
    def _title(cls, value: str) -> str:
        return clean_text(value, allow_newlines=False)


class ListTasksArgs(ToolArgs):
    status: Literal["open", "done"] | None = None


class TaskIdArgs(ToolArgs):
    task_id: TaskId


def task_row(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "title": row["title"],
        "status": row["status"],
        "due_at": row["due_at"],
        "created_at": row["created_at"],
        "completed_at": row["completed_at"],
    }


def create_task(ctx: ToolContext, args: CreateTaskArgs) -> dict[str, Any]:
    due = None
    if args.due_at is not None:
        due_dt = args.due_at
        if due_dt.tzinfo is None:
            due_dt = due_dt.replace(tzinfo=ZoneInfo(ctx.settings.timezone))
        due = iso(due_dt)
    cur = ctx.conn.execute(
        "INSERT INTO tasks (title, status, due_at, created_at) VALUES (?, 'open', ?, ?)",
        (args.title, due, iso(ctx.clock())),
    )
    return {"task_id": cur.lastrowid, "title": args.title, "due_at": due}


def fetch_tasks(conn: sqlite3.Connection, status: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
    if status is None:
        rows = conn.execute("SELECT * FROM tasks ORDER BY id LIMIT ?", (limit,)).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM tasks WHERE status = ? ORDER BY id LIMIT ?", (status, limit)
        ).fetchall()
    return [task_row(row) for row in rows]


def list_tasks(ctx: ToolContext, args: ListTasksArgs) -> dict[str, Any]:
    tasks = fetch_tasks(ctx.conn, args.status)
    return {"tasks": tasks, "count": len(tasks)}


def complete_task(ctx: ToolContext, args: TaskIdArgs) -> dict[str, Any]:
    row = ctx.conn.execute("SELECT status FROM tasks WHERE id = ?", (args.task_id,)).fetchone()
    if row is None:
        raise ToolError("not_found")
    if row["status"] == "done":
        return {"task_id": args.task_id, "status": "already_done"}
    ctx.conn.execute(
        "UPDATE tasks SET status = 'done', completed_at = ? WHERE id = ? AND status = 'open'",
        (iso(ctx.clock()), args.task_id),
    )
    return {"task_id": args.task_id, "status": "done"}
