"""Static permission matrix (blueprint section 06). The model cannot change it.

ALLOW              local time, list tasks/notes
ALLOW_WITH_INTENT  create/complete task, save note - only for a direct, authenticated user turn
CONFIRM            delete notes / clear history - requires the approval protocol
DENY               everything else (shell, files, credentials, purchases, URLs, ...) and unknown tools
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, ValidationError

from .permissions.scopes import scope_decision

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
    # --- 0.3
    scope_modes: Mapping[str, str] | None = None  # owner's scope settings for this turn
    external_provider: bool = False  # results go to a cloud model
    automation_stopped: bool = False  # emergency stop latched
    services: Any = None
    trusted_urls: frozenset[str] = frozenset()  # URLs the owner typed in this message
    run_id: str | None = None
    # --- 0.4
    tool_modes: Mapping[str, str] | None = None  # owner's per-tool overrides: "ask" | "off" (tighten only)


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

    if spec.permission is Permission.DENY:
        return PolicyResult(Decision.DENY, "denied_by_policy", spec)
    if spec.automation and turn.automation_stopped:
        return PolicyResult(Decision.DENY, "emergency_stop_active", spec)

    # 0.3 scopes: the owner's per-capability modes (off / ask / allow), enforced here in code.
    required = set(spec.scopes)
    if spec.scope_fn is not None:
        required |= set(spec.scope_fn(args, turn))
    scope_mode, culprit = scope_decision(required, turn.scope_modes)
    if scope_mode == "off":
        return PolicyResult(Decision.DENY, f"scope_off:{culprit}", spec)

    # 0.4 per-tool overrides by the owner (deny-by-default stays: an override can never loosen a decision)
    tool_mode = (turn.tool_modes or {}).get(spec.name)
    if tool_mode == "off":
        return PolicyResult(Decision.DENY, "tool_off", spec)

    if spec.guard is not None:
        tightened = spec.guard(args, turn)
        if tightened is not None:
            kind, reason = tightened
            if kind == "deny":
                return PolicyResult(Decision.DENY, reason, spec)
            if kind == "confirm":
                return PolicyResult(Decision.CONFIRM, reason, spec, args)

    if scope_mode == "ask":
        return PolicyResult(Decision.CONFIRM, f"scope_ask:{culprit}", spec, args)
    if tool_mode == "ask":
        return PolicyResult(Decision.CONFIRM, "tool_ask", spec, args)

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
