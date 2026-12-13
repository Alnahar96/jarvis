"""Typed tool registry for release 0.1."""

from __future__ import annotations

from ..memory.sensitivity import classify
from ..policy import Permission
from . import (desktop_tools, dev_tools, document_edit_tools, engine_tools, external_tools, file_tools, history,
               integration_tools, memory_tools, notes, tasks, time_tool, web_tools, workflow_tools)
from .registry import ToolArgs, ToolContext, ToolError, ToolRegistry, ToolSpec, TransientToolError


def _no_secrets_in_title(args: tasks.CreateTaskArgs, turn: object) -> tuple[str, str] | None:
    return ("deny", "secret_not_stored") if classify(args.title).level == "secret" else None


def build_default_registry() -> ToolRegistry:
    registry = ToolRegistry()
    registry.register(ToolSpec(
        name="get_time",
        description="Current date and time in an IANA timezone (default: configured timezone).",
        args_model=time_tool.GetTimeArgs,
        permission=Permission.ALLOW,
        mutating=False,
        handler=time_tool.get_time,
    ))
    registry.register(ToolSpec(
        name="create_task",
        description="Create a local task with a title and optional due date (ISO 8601).",
        args_model=tasks.CreateTaskArgs,
        permission=Permission.ALLOW_WITH_INTENT,
        mutating=True,
        handler=tasks.create_task,
        guard=_no_secrets_in_title,
    ))
    registry.register(ToolSpec(
        name="list_tasks",
        description="List local tasks, optionally filtered by status (open|done).",
        args_model=tasks.ListTasksArgs,
        permission=Permission.ALLOW,
        mutating=False,
        handler=tasks.list_tasks,
    ))
    registry.register(ToolSpec(
        name="complete_task",
        description="Mark a task as done by its numeric ID.",
        args_model=tasks.TaskIdArgs,
        permission=Permission.ALLOW_WITH_INTENT,
        mutating=True,
        handler=tasks.complete_task,
    ))
    registry.register(ToolSpec(
        name="save_note",
        description="Save an explicit note the user asked to remember (also stored as a memory).",
        args_model=notes.SaveNoteArgs,
        permission=Permission.ALLOW_WITH_INTENT,
        mutating=True,
        handler=notes.save_note,
        summarize=notes.summarize_save_note,
        guard=notes.guard_sensitive_text,
    ))
    registry.register(ToolSpec(
        name="list_notes",
        description="List saved notes.",
        args_model=notes.ListNotesArgs,
        permission=Permission.ALLOW,
        mutating=False,
        handler=notes.list_notes,
    ))
    registry.register(ToolSpec(
        name="delete_note",
        description="Delete a saved note by ID. Requires explicit user confirmation.",
        args_model=notes.NoteIdArgs,
        permission=Permission.CONFIRM,
        mutating=True,
        handler=notes.delete_note,
        summarize=notes.summarize_delete_note,
    ))
    registry.register(ToolSpec(
        name="clear_history",
        description="Clear this conversation's history. Requires explicit user confirmation.",
        args_model=history.ClearHistoryArgs,
        permission=Permission.CONFIRM,
        mutating=True,
        handler=history.clear_history,
        summarize=history.summarize_clear_history,
    ))
    registry.register(ToolSpec(
        name="search_memory",
        description="Search saved memories (preferences, facts, projects, tasks, past actions) by meaning and keywords.",
        args_model=memory_tools.SearchMemoryArgs,
        permission=Permission.ALLOW,
        mutating=False,
        handler=memory_tools.search_memory,
    ))
    registry.register(ToolSpec(
        name="list_memories",
        description="List the most recent saved memories, optionally by category.",
        args_model=memory_tools.ListMemoriesArgs,
        permission=Permission.ALLOW,
        mutating=False,
        handler=memory_tools.list_memories,
    ))
    registry.register(ToolSpec(
        name="save_memory",
        description=("Save a memory ONLY when the user explicitly asks you to remember something. "
                     "Categories: preference, semantic (facts), project, task."),
        args_model=memory_tools.SaveMemoryArgs,
        permission=Permission.ALLOW_WITH_INTENT,
        mutating=True,
        handler=memory_tools.save_memory,
        summarize=memory_tools.summarize_save_memory,
        guard=memory_tools.guard_save_memory,
    ))
    registry.register(ToolSpec(
        name="forget_memory",
        description="Delete a saved memory by ID. Requires explicit user confirmation.",
        args_model=memory_tools.MemoryIdArgs,
        permission=Permission.CONFIRM,
        mutating=True,
        handler=memory_tools.forget_memory,
        summarize=memory_tools.summarize_forget_memory,
    ))
    # 0.3: files, developer, desktop/vision, web. Every one passes the same policy, scopes and approvals.
    for module in (file_tools, dev_tools, desktop_tools, web_tools, engine_tools, integration_tools, external_tools,
                   workflow_tools, document_edit_tools):
        for spec in module.specs():
            registry.register(spec)
    return registry


__all__ = [
    "ToolArgs",
    "ToolContext",
    "ToolError",
    "ToolRegistry",
    "ToolSpec",
    "TransientToolError",
    "build_default_registry",
]
