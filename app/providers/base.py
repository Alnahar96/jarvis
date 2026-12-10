"""Provider protocol. A provider PROPOSES tool calls or answers; it never executes anything."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal, Protocol, runtime_checkable


@dataclass(frozen=True)
class ChatMessage:
    role: Literal["user", "assistant"]
    content: str


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: Any  # validated by the policy layer; may be malformed when proposed by a model
    meta: dict[str, Any] | None = None  # opaque provider data (e.g. Gemini thought signature)


@dataclass(frozen=True)
class ToolResult:
    """The actual outcome of a proposed call, as executed (or refused) by the server."""

    call_id: str
    name: str
    arguments: dict[str, Any]
    status: Literal["ok", "denied", "error", "pending_approval"]
    output: dict[str, Any] | None = None
    error_code: str | None = None
    approval: dict[str, Any] | None = None

    def for_model(self) -> dict[str, Any]:
        """What the model is told about the result (never more than the user would see)."""
        data: dict[str, Any] = {"status": self.status}
        if self.output is not None:
            data["output"] = self.output
        if self.error_code:
            data["error_code"] = self.error_code
        if self.approval:
            data["approval"] = {
                "summary": self.approval.get("summary"),
                "note": "Waiting for the user to press Confirm in the UI. Not executed yet.",
            }
        return data


@dataclass(frozen=True)
class RoundTrace:
    """One completed tool round of the current turn: what the model proposed and what really happened."""

    calls: tuple[ToolCall, ...]
    results: tuple[ToolResult, ...]
    text: str | None = None
    meta: dict[str, Any] | None = None  # provider-specific round data (e.g. OpenAI output items)


@dataclass(frozen=True)
class ProviderRequest:
    messages: tuple[ChatMessage, ...]  # bounded recent history; the current user message is last
    tools: tuple[dict[str, Any], ...]
    tool_results: tuple[ToolResult, ...] = ()  # flattened results of all rounds (fake provider uses this)
    round: int = 0
    max_output_tokens: int = 800
    timezone: str = "Europe/Berlin"
    system: str = ""
    rounds: tuple[RoundTrace, ...] = ()
    tool_choice: str = "auto"  # auto | none | required | <tool name>
    temperature: float | None = None
    purpose: str = "chat"


@dataclass(frozen=True)
class ProviderResponse:
    text: str | None = None
    tool_calls: tuple[ToolCall, ...] = field(default_factory=tuple)
    input_tokens: int = 0
    output_tokens: int = 0
    model: str | None = None
    meta: dict[str, Any] | None = None


class ProviderError(Exception):
    """Provider failure with a stable code. `retryable` failures may be retried (calls only propose)."""

    def __init__(self, code: str = "provider_error", *, retryable: bool = False,
                 retry_after: float | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.retryable = retryable
        self.retry_after = retry_after


@runtime_checkable
class Provider(Protocol):
    name: str
    kind: Literal["fake", "real"]
    external: bool  # True if calls leave this machine (cloud API)
    model: str | None

    async def complete(self, request: ProviderRequest) -> ProviderResponse: ...
