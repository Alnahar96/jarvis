"""Bounded tool-calling loop (blueprint section 05).

user message -> limited context -> provider proposes -> policy check -> execute registered tool
-> record result -> provider writes final reply from actual results.

Limits: <= max_tool_rounds (hard cap 4) tool rounds, per-call provider timeout (<= 30 s),
total request deadline, <= max_calls_per_round calls per round. The model cannot change
policy, permissions or budget. Only actual execution results are reported.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import Any

from .approvals import ApprovalService
from .audit import AuditLog, safe_name
from .budget import BudgetExceeded, DailyBudget, UsageTracker
from .config import Settings
from .db import Database
from .i18n import detect_language, t
from .memory.service import MemoryService
from .policy import Decision, TurnContext, evaluate
from .prompts import build_system_prompt
from .providers.base import (
    ChatMessage,
    Provider,
    ProviderError,
    ProviderRequest,
    ProviderResponse,
    RoundTrace,
    ToolCall,
    ToolResult,
)
from .providers.manager import ProviderManager
from .tools.executor import execute_tool
from .tools.registry import ToolError, ToolRegistry
from .util import Clock

log = logging.getLogger("jarvis.orchestrator")

# Provider error code -> (HTTP status, public error code)
PROVIDER_FAILURES = {
    "provider_timeout": (503, "provider_timeout"),
    "provider_rate_limited": (429, "provider_rate_limited"),
    "provider_auth_failed": (503, "provider_auth_failed"),
    "provider_model_not_found": (503, "provider_model_not_found"),
    "provider_unreachable": (503, "provider_unreachable"),
    "provider_blocked": (503, "provider_blocked"),
}


class ProviderFailure(Exception):
    """The turn could not be completed because of the provider, budget or deadline."""

    def __init__(self, code: str, http_status: int = 503) -> None:
        super().__init__(code)
        self.code = code
        self.http_status = http_status


@dataclass
class ActionRecord:
    call_id: str
    tool: str
    status: str  # ok | denied | error | pending_approval
    round: int
    result: dict[str, Any] | None = None
    error_code: str | None = None
    approval: dict[str, Any] | None = None
    agent: str | None = None

    def public(self) -> dict[str, Any]:
        data = {
            "call_id": self.call_id,
            "tool": self.tool,
            "status": self.status,
            "round": self.round,
            "result": self.result,
            "error_code": self.error_code,
            "approval": self.approval,
        }
        if self.agent:
            data["agent"] = self.agent
        return data


@dataclass
class TurnOutcome:
    reply: str
    reply_source: str  # "provider" | "system"
    actions: list[ActionRecord] = field(default_factory=list)
    partial: bool = False
    error_code: str | None = None
    provider_calls: int = 0
    agents: list[dict[str, Any]] = field(default_factory=list)
    memories_used: list[dict[str, Any]] = field(default_factory=list)
    route: dict[str, Any] | None = None


@dataclass(frozen=True)
class LoopConfig:
    """What one bounded loop may do: which tools, which instructions, how long."""

    agent: str | None = None
    allowed_tools: frozenset[str] | None = None  # None = every registered tool
    instructions: str = ""
    context_blocks: tuple[str, ...] = ()
    timeout_s: float | None = None
    untrusted_context: bool = False


class Orchestrator:
    def __init__(
        self,
        *,
        settings: Settings,
        db: Database,
        registry: ToolRegistry,
        providers: ProviderManager,
        audit: AuditLog,
        approvals: ApprovalService,
        budget: DailyBudget,
        usage: UsageTracker,
        clock: Clock,
        memory: MemoryService | None = None,
    ) -> None:
        self.memory = memory
        self.settings = settings
        self.db = db
        self.registry = registry
        self.providers = providers
        self.audit = audit
        self.approvals = approvals
        self.budget = budget
        self.usage = usage
        self.clock = clock

    @property
    def provider(self) -> Provider:
        return self.providers.active()

    async def run_turn(
        self,
        *,
        session_id: str,
        request_id: str,
        user_message: str,
        history: list[ChatMessage],
        idempotency_key: str | None,
        reply_language: str | None = None,
    ) -> TurnOutcome:
        memory_ctx = self.retrieve_memories(user_message, session_id, request_id, agent=None)
        config = LoopConfig(context_blocks=(memory_ctx.block,) if memory_ctx and memory_ctx.block else (),
                            untrusted_context=bool(memory_ctx and memory_ctx.untrusted))
        outcome = await self.run_loop(
            config, session_id=session_id, request_id=request_id, user_message=user_message,
            history=history, idempotency_key=idempotency_key, reply_language=reply_language,
        )
        outcome.memories_used = memory_ctx.items if memory_ctx else []
        self.record_actions(outcome.actions, request_id)
        return outcome

    # ------------------------------------------------------------------ memory integration
    def retrieve_memories(self, query: str, session_id: str, request_id: str, agent: str | None) -> Any:
        """Relevant, authorized memories for real models only (the fake provider cannot use them)."""
        provider = self.provider
        if self.memory is None or provider.kind != "real":
            return None
        ctx = self.memory.context_for_prompt(query, external=provider.external, session_id=session_id)
        self.audit.record(event_type="memory_retrieval", status="ok", request_id=request_id, agent=agent,
                          provider=provider.name, external=provider.external, item_count=len(ctx.items),
                          error_code="suspicious_excluded" if ctx.excluded_suspicious else None)
        return ctx

    def record_actions(self, actions: list[ActionRecord], request_id: str) -> None:
        if self.memory is None:
            return
        stored = self.memory.record_actions(actions, request_id)
        if stored:
            self.audit.record(event_type="memory_write", status="ok", request_id=request_id, tool="episodic",
                              item_count=stored)

    async def summarize_text(self, transcript: str, previous: str | None, request_id: str) -> str | None:
        """Conversation summary by the active real provider (opt-in: JARVIS_SUMMARIZER=provider)."""
        provider = self.provider
        if provider.kind != "real":
            return None
        prompt = ("Summarize this conversation for long-term memory in at most 8 short bullet points, in the "
                  "conversation's language. Keep facts, decisions, preferences and open tasks. Never add facts."
                  + (f"\n\nPrevious summary:\n{previous}" if previous else "") + f"\n\nConversation:\n{transcript}")
        request = ProviderRequest(messages=(ChatMessage("user", prompt),), tools=(), max_output_tokens=400,
                                  system="You write faithful, compact summaries.", purpose="summarize",
                                  tool_choice="none")
        try:
            response = await self._call_provider(provider, request, self.settings.provider_timeout_s, request_id,
                                                 "memory")
        except ProviderFailure:
            return None
        return (response.text or "").strip()[:1500] or None

    async def run_loop(
        self,
        config: LoopConfig,
        *,
        session_id: str,
        request_id: str,
        user_message: str,
        history: list[ChatMessage],
        idempotency_key: str | None,
        reply_language: str | None = None,
        deadline: float | None = None,
    ) -> TurnOutcome:
        settings = self.settings
        provider = self.provider
        now = time.monotonic()
        deadline = min(deadline or now + settings.request_deadline_s, now + (config.timeout_s or settings.request_deadline_s))
        lang = reply_language or detect_language(user_message)
        turn = TurnContext(direct_user_message=True, untrusted_content_in_context=config.untrusted_context,
                           user_message=user_message)
        tools = tuple(
            schema for schema in self.registry.schemas()
            if config.allowed_tools is None or schema["name"] in config.allowed_tools
        )
        system = build_system_prompt(settings, self.clock, lang, agent_instructions=config.instructions,
                                     context_blocks=list(config.context_blocks))
        actions: list[ActionRecord] = []
        results: list[ToolResult] = []
        rounds: list[RoundTrace] = []
        provider_calls = 0

        for round_no in range(settings.max_tool_rounds + 1):
            remaining = deadline - time.monotonic()
            try:
                if remaining <= 0:
                    raise ProviderFailure("deadline_exceeded")
                request = ProviderRequest(
                    messages=tuple(history),
                    tools=tools,
                    tool_results=tuple(results),
                    round=round_no,
                    max_output_tokens=settings.max_output_tokens,
                    timezone=settings.timezone,
                    system=system,
                    rounds=tuple(rounds),
                )
                provider_calls += 1
                response = await self._call_provider(
                    provider, request, min(settings.provider_timeout_s, remaining), request_id, config.agent
                )
            except ProviderFailure as failure:
                if actions:  # never hide side effects that already happened
                    return TurnOutcome(
                        reply=t(lang, "provider_failed_partial", code=failure.code),
                        reply_source="system", actions=actions, partial=True,
                        error_code=failure.code, provider_calls=provider_calls,
                    )
                raise

            if not response.tool_calls:
                return TurnOutcome(
                    reply=(response.text or "").strip(), reply_source="provider",
                    actions=actions, provider_calls=provider_calls,
                )

            if round_no >= settings.max_tool_rounds:
                self.audit.record(event_type="loop_limit", status="stopped", request_id=request_id,
                                  error_code="max_tool_rounds", agent=config.agent)
                return TurnOutcome(
                    reply=t(lang, "partial"), reply_source="system", actions=actions, partial=True,
                    error_code="max_tool_rounds", provider_calls=provider_calls,
                )

            round_results: list[ToolResult] = []
            for index, call in enumerate(response.tool_calls):
                if index >= settings.max_calls_per_round:
                    record = self._deny(call, round_no, "too_many_calls", request_id, config.agent)
                elif config.allowed_tools is not None and call.name not in config.allowed_tools \
                        and self.registry.get(call.name) is not None:
                    record = self._deny(call, round_no, "agent_not_permitted", request_id, config.agent)
                else:
                    record = self._handle_call(call, round_no, index, session_id, request_id,
                                               idempotency_key, turn, lang, config.agent)
                actions.append(record)
                result = ToolResult(
                    call_id=record.call_id,
                    name=record.tool,
                    arguments=call.arguments if isinstance(call.arguments, dict) else {},
                    status=record.status,  # type: ignore[arg-type]
                    output=record.result,
                    error_code=record.error_code,
                    approval=record.approval,
                )
                results.append(result)
                round_results.append(result)
            rounds.append(RoundTrace(calls=response.tool_calls, results=tuple(round_results),
                                     text=response.text, meta=response.meta))

        raise AssertionError("unreachable")  # pragma: no cover

    async def _call_provider(
        self, provider: Provider, request: ProviderRequest, timeout: float, request_id: str, agent: str | None
    ) -> ProviderResponse:
        billable = self.providers.active_billable() if provider is self.providers.active() else False
        if provider.external:
            try:
                self.budget.reserve(billable=billable)
            except BudgetExceeded as exc:
                self.audit.record(event_type="budget_blocked", status="denied", request_id=request_id,
                                  provider=provider.name, external=True, error_code=exc.code, agent=agent)
                raise ProviderFailure(exc.code, http_status=429) from None
        try:
            response = await asyncio.wait_for(provider.complete(request), timeout=timeout)
        except TimeoutError:
            self._audit_provider(provider, request_id, "timeout", "provider_timeout", agent)
            raise ProviderFailure("provider_timeout") from None
        except ProviderError as exc:
            self._audit_provider(provider, request_id, "error", safe_name(exc.code), agent)
            status, code = PROVIDER_FAILURES.get(exc.code, (503, "provider_error"))
            raise ProviderFailure(code, http_status=status) from None
        except Exception:
            log.exception("provider %s raised an unexpected error", provider.name)
            self._audit_provider(provider, request_id, "error", "provider_error", agent)
            raise ProviderFailure("provider_error") from None

        if not isinstance(response, ProviderResponse) or not all(
            isinstance(call, ToolCall) for call in response.tool_calls
        ):
            self._audit_provider(provider, request_id, "error", "malformed_response", agent)
            raise ProviderFailure("provider_error")
        self._audit_provider(provider, request_id, "ok", None, agent)
        if provider.external:
            self.usage.record(provider=provider.name, model=response.model or provider.model, purpose=request.purpose,
                              input_tokens=response.input_tokens, output_tokens=response.output_tokens,
                              billable=billable, request_id=request_id)
        return response

    def _audit_provider(self, provider: Provider, request_id: str, status: str, error_code: str | None,
                        agent: str | None) -> None:
        self.audit.record(
            event_type="provider_call",
            status=status,
            request_id=request_id,
            provider=provider.name,
            external=provider.external,
            error_code=error_code,
            agent=agent,
        )

    def _deny(self, call: ToolCall, round_no: int, reason: str, request_id: str, agent: str | None) -> ActionRecord:
        name = call.name if isinstance(call.name, str) else "invalid_name"
        self.audit.record(event_type="tool_call", status="denied", request_id=request_id,
                          tool=name, error_code=reason, agent=agent)
        return ActionRecord(call_id=str(call.id), tool=safe_name(name) or "invalid_name",
                            status="denied", round=round_no, error_code=reason, agent=agent)

    def _handle_call(
        self,
        call: ToolCall,
        round_no: int,
        index: int,
        session_id: str,
        request_id: str,
        idempotency_key: str | None,
        turn: TurnContext,
        lang: str,
        agent: str | None,
    ) -> ActionRecord:
        verdict = evaluate(call.name, call.arguments, self.registry, turn)
        if verdict.decision is Decision.DENY:
            return self._deny(call, round_no, verdict.reason, request_id, agent)
        spec, args = verdict.spec, verdict.args
        assert spec is not None and args is not None

        if verdict.decision is Decision.CONFIRM:
            try:
                approval = self.approvals.create(
                    session_id=session_id, request_id=request_id, spec=spec, args=args, lang=lang,
                    reason=verdict.reason,
                )
            except ToolError as exc:
                self.audit.record(event_type="tool_call", status="error", request_id=request_id,
                                  tool=spec.name, error_code=exc.code, agent=agent)
                return ActionRecord(call.id, spec.name, "error", round_no, error_code=exc.code, agent=agent)
            self.audit.record(event_type="tool_call", status="pending_approval", request_id=request_id,
                              tool=spec.name, error_code=None if verdict.reason == "confirmation_required" else verdict.reason,
                              agent=agent)
            return ActionRecord(call.id, spec.name, "pending_approval", round_no, approval=approval, agent=agent)

        key = None
        if spec.mutating and idempotency_key:
            key = f"{idempotency_key}:{agent or 'main'}:{round_no}:{index}"
        try:
            output = execute_tool(
                self.db, spec, args,
                settings=self.settings, clock=self.clock, session_id=session_id, idempotency_key=key,
                external_provider=self.provider.external,
            )
        except ToolError as exc:
            self.audit.record(event_type="tool_call", status="error", request_id=request_id,
                              tool=spec.name, error_code=exc.code, agent=agent)
            return ActionRecord(call.id, spec.name, "error", round_no, error_code=exc.code, agent=agent)
        except Exception:
            log.exception("tool %s failed unexpectedly", spec.name)
            self.audit.record(event_type="tool_call", status="error", request_id=request_id,
                              tool=spec.name, error_code="tool_failed", agent=agent)
            return ActionRecord(call.id, spec.name, "error", round_no, error_code="tool_failed", agent=agent)
        self.audit.record(event_type="tool_call", status="ok", request_id=request_id, tool=spec.name, agent=agent)
        return ActionRecord(call.id, spec.name, "ok", round_no, result=output, agent=agent)
