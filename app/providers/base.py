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


@dataclass(frozen=True)
class ProviderRequest:
    messages: tuple[ChatMessage, ...]  # bounded recent history; the current user message is last
    tools: tuple[dict[str, Any], ...]
    tool_results: tuple[ToolResult, ...] = ()
    round: int = 0
    max_output_tokens: int = 800
    timezone: str = "Europe/Berlin"


@dataclass(frozen=True)
class ProviderResponse:
    text: str | None = None
    tool_calls: tuple[ToolCall, ...] = field(default_factory=tuple)
    input_tokens: int = 0
    output_tokens: int = 0


class ProviderError(Exception):
    def __init__(self, code: str = "provider_error") -> None:
        super().__init__(code)
        self.code = code


@runtime_checkable
class Provider(Protocol):
    name: str
    kind: Literal["fake", "real"]
    external: bool  # True if calls leave this machine (cloud API)
    model: str | None

    async def complete(self, request: ProviderRequest) -> ProviderResponse: ...
