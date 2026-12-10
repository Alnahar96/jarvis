"""Typed tool registry for release 0.1."""

from __future__ import annotations

from ..policy import Permission
from . import history, notes, tasks, time_tool
from .registry import ToolArgs, ToolContext, ToolError, ToolRegistry, ToolSpec, TransientToolError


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
        description="Save an explicit note the user asked to remember.",
        args_model=notes.SaveNoteArgs,
        permission=Permission.ALLOW_WITH_INTENT,
        mutating=True,
        handler=notes.save_note,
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
