from __future__ import annotations

import pytest

from app.policy import DENIED_TOOL_NAMES, Decision, Permission, TurnContext, evaluate
from app.tools import ToolArgs, ToolRegistry, ToolSpec, build_default_registry

USER_TURN = TurnContext(direct_user_message=True)


@pytest.mark.parametrize(
    ("tool", "args", "decision"),
    [
        ("get_time", {}, Decision.ALLOW),
        ("list_tasks", {}, Decision.ALLOW),
        ("list_notes", {}, Decision.ALLOW),
        ("create_task", {"title": "x"}, Decision.ALLOW),
        ("complete_task", {"task_id": 1}, Decision.ALLOW),
        ("save_note", {"text": "x"}, Decision.ALLOW),
        ("delete_note", {"note_id": 1}, Decision.CONFIRM),
        ("clear_history", {}, Decision.CONFIRM),
    ],
)
def test_permission_matrix_for_direct_user_turns(tool: str, args: dict, decision: Decision) -> None:
    assert evaluate(tool, args, build_default_registry(), USER_TURN).decision is decision


@pytest.mark.parametrize("tool", ["run_shell", "read_file", "send_email", "purchase", "fetch_url", "nope"])
def test_unknown_and_dangerous_tools_are_denied(tool: str) -> None:
    result = evaluate(tool, {}, build_default_registry(), USER_TURN)
    assert result.decision is Decision.DENY and result.reason == "unknown_tool"


def test_denylisted_names_stay_denied_even_if_registered() -> None:
    registry = ToolRegistry()
    registry.register(ToolSpec("run_shell", "", ToolArgs, Permission.ALLOW, False, lambda c, a: {}))
    assert "run_shell" in DENIED_TOOL_NAMES
    assert evaluate("run_shell", {}, registry, USER_TURN).decision is Decision.DENY


@pytest.mark.parametrize("args", [None, [], "task 1", {"task_id": "abc"}, {"task_id": 1, "extra": 2}])
def test_malformed_arguments_are_denied(args: object) -> None:
    result = evaluate("complete_task", args, build_default_registry(), USER_TURN)
    assert result.decision is Decision.DENY and result.reason == "invalid_arguments"


@pytest.mark.parametrize("tool,args", [("create_task", {"title": "x"}), ("save_note", {"text": "x"})])
def test_untrusted_context_escalates_intent_tools_to_confirmation(tool: str, args: dict) -> None:
    turn = TurnContext(direct_user_message=True, untrusted_content_in_context=True)
    assert evaluate(tool, args, build_default_registry(), turn).decision is Decision.CONFIRM


def test_non_user_turns_cannot_mutate_without_confirmation() -> None:
    turn = TurnContext(direct_user_message=False)
    assert evaluate("create_task", {"title": "x"}, build_default_registry(), turn).decision is Decision.CONFIRM
    assert evaluate("get_time", {}, build_default_registry(), turn).decision is Decision.ALLOW
