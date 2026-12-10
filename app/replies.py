"""Turns actual tool results into human-readable replies (used by the fake provider and approvals)."""

from __future__ import annotations

from .i18n import t
from .providers.base import ToolResult


def format_tool_result(lang: str, result: ToolResult) -> str:
    if result.status == "pending_approval":
        summary = (result.approval or {}).get("summary", result.name)
        return t(lang, "pending", summary=summary)
    if result.status == "denied":
        code = result.error_code or "denied"
        return t(lang, "denied", reason=t(lang, f"reason_{code}", default=code))
    if result.status == "error":
        if result.error_code == "not_found":
            args = result.arguments or {}
            if "task_id" in args:
                return t(lang, "not_found", what=t(lang, "what_task"), id=args["task_id"])
            if "note_id" in args:
                return t(lang, "not_found", what=t(lang, "what_note"), id=args["note_id"])
        return t(lang, "failed", code=result.error_code or "error")

    out = result.output or {}
    name = result.name
    if name == "get_time":
        return t(lang, "time", time=out["local_time"], date=out["local_date"], tz=out["timezone"])
    if name == "create_task":
        return t(lang, "task_created", id=out["task_id"], title=out["title"])
    if name == "list_tasks":
        tasks = out.get("tasks", [])
        if not tasks:
            return t(lang, "tasks_empty")
        lines = [t(lang, "tasks_header")]
        for task in tasks:
            state = t(lang, "state_done" if task["status"] == "done" else "state_open")
            lines.append(t(lang, "task_line", id=task["id"], state=state, title=task["title"]))
        return "\n".join(lines)
    if name == "complete_task":
        key = "task_already_done" if out.get("status") == "already_done" else "task_completed"
        return t(lang, key, id=out["task_id"])
    if name == "save_note":
        return t(lang, "note_saved", id=out["note_id"], text=out["text"])
    if name == "list_notes":
        notes = out.get("notes", [])
        if not notes:
            return t(lang, "notes_empty")
        lines = [t(lang, "notes_header")]
        lines.extend(t(lang, "note_line", id=note["id"], text=note["text"]) for note in notes)
        return "\n".join(lines)
    if name == "delete_note":
        return t(lang, "note_deleted", id=out["note_id"])
    if name == "clear_history":
        return t(lang, "history_cleared")
    return t(lang, "done_generic", tool=name)
