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
        base, _, detail = code.partition(":")
        return t(lang, "denied", reason=t(lang, f"reason_{base}", default=code, scope=detail))
    if result.status == "error":
        if result.error_code == "not_found":
            args = result.arguments or {}
            if "task_id" in args:
                return t(lang, "not_found", what=t(lang, "what_task"), id=args["task_id"])
            if "note_id" in args:
                return t(lang, "not_found", what=t(lang, "what_note"), id=args["note_id"])
            if "memory_id" in args:
                return t(lang, "not_found", what=t(lang, "what_memory"), id=args["memory_id"])
        if result.error_code in ("secret_not_stored", "consent_required"):
            return t(lang, "denied", reason=t(lang, f"reason_{result.error_code}"))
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
        key = "note_duplicate" if out.get("duplicate") else "note_saved"
        return t(lang, key, id=out["note_id"], text=out["text"])
    if name in ("search_memory", "list_memories"):
        memories = out.get("memories", [])
        if not memories:
            return t(lang, "memories_empty")
        lines = [t(lang, "memories_header")]
        lines.extend(t(lang, "memory_line", id=m["id"], category=t(lang, f"category_{m['category']}",
                                                                   default=m["category"]), text=m["content"])
                     for m in memories)
        return "\n".join(lines)
    if name == "save_memory":
        if out.get("duplicate"):
            return t(lang, "memory_duplicate", id=out["memory_id"])
        return t(lang, "memory_saved", id=out["memory_id"],
                 category=t(lang, f"category_{out['category']}", default=out["category"]))
    if name == "forget_memory":
        return t(lang, "memory_forgotten", id=out["memory_id"])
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
    from .replies_v3 import format_v3

    formatted = format_v3(lang, name, out)
    if formatted is not None:
        return formatted
    return t(lang, "done_generic", tool=name)
