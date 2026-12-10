"""Static permission matrix (blueprint section 06). The model cannot change it.

ALLOW              local time, list tasks/notes
ALLOW_WITH_INTENT  create/complete task, save note - only for a direct, authenticated user turn
CONFIRM            delete notes / clear history - requires the approval protocol
DENY               everything else (shell, files, credentials, purchases, URLs, ...) and unknown tools
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, ValidationError

if TYPE_CHECKING:
    from .tools.registry import ToolRegistry, ToolSpec


class Permission(StrEnum):
    ALLOW = "allow"
    ALLOW_WITH_INTENT = "allow_with_intent"
    CONFIRM = "confirm"
    DENY = "deny"


class Decision(StrEnum):
    ALLOW = "allow"
    CONFIRM = "confirm"
    DENY = "deny"


# Capabilities that are denied by default even if someone registers a tool with this name.
DENIED_TOOL_NAMES = frozenset(
    {
        "shell",
        "run_shell",
        "run_command",
        "exec",
        "execute",
        "python",
        "read_file",
        "write_file",
        "delete_file",
        "list_files",
        "http_request",
        "fetch_url",
        "open_url",
        "browse",
        "send_email",
        "purchase",
        "pay",
        "get_credentials",
        "read_secrets",
        "set_policy",
        "change_permissions",
        "set_budget",
        "sudo",
    }
)


@dataclass(frozen=True)
class TurnContext:
    """Facts about the current turn that the policy may rely on."""

    direct_user_message: bool
    untrusted_content_in_context: bool = False
    user_message: str = ""


@dataclass(frozen=True)
class PolicyResult:
    decision: Decision
    reason: str
    spec: ToolSpec | None = None
    args: BaseModel | None = None


def evaluate(
    tool_name: str, raw_args: Any, registry: ToolRegistry, turn: TurnContext
) -> PolicyResult:
    if not isinstance(tool_name, str) or tool_name in DENIED_TOOL_NAMES:
        return PolicyResult(Decision.DENY, "unknown_tool")
    spec = registry.get(tool_name)
    if spec is None:
        return PolicyResult(Decision.DENY, "unknown_tool")
    if not isinstance(raw_args, dict):
        return PolicyResult(Decision.DENY, "invalid_arguments", spec)
    try:
        args = spec.args_model.model_validate(raw_args)
    except ValidationError:
        return PolicyResult(Decision.DENY, "invalid_arguments", spec)

    if spec.guard is not None:
        tightened = spec.guard(args, turn)
        if tightened is not None:
            kind, reason = tightened
            if kind == "deny":
                return PolicyResult(Decision.DENY, reason, spec)
            if kind == "confirm" and spec.permission is not Permission.DENY:
                return PolicyResult(Decision.CONFIRM, reason, spec, args)

    if spec.permission is Permission.ALLOW:
        return PolicyResult(Decision.ALLOW, "allowed", spec, args)
    if spec.permission is Permission.ALLOW_WITH_INTENT:
        if turn.direct_user_message and not turn.untrusted_content_in_context:
            return PolicyResult(Decision.ALLOW, "direct_user_intent", spec, args)
        # Untrusted content may have steered the model: escalate to explicit confirmation.
        return PolicyResult(Decision.CONFIRM, "intent_unverified", spec, args)
    if spec.permission is Permission.CONFIRM:
        return PolicyResult(Decision.CONFIRM, "confirmation_required", spec, args)
    return PolicyResult(Decision.DENY, "denied_by_policy", spec)
