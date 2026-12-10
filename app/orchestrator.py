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
from .budget import BudgetExceeded, DailyBudget
from .config import Settings
from .db import Database
from .i18n import detect_language, t
from .policy import Decision, TurnContext, evaluate
from .providers.base import (
    ChatMessage,
    Provider,
    ProviderError,
    ProviderRequest,
    ProviderResponse,
    ToolCall,
    ToolResult,
)
from .tools.executor import execute_tool
from .tools.registry import ToolError, ToolRegistry
from .util import Clock

log = logging.getLogger("jarvis.orchestrator")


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

    def public(self) -> dict[str, Any]:
        return {
            "call_id": self.call_id,
            "tool": self.tool,
            "status": self.status,
            "round": self.round,
            "result": self.result,
            "error_code": self.error_code,
            "approval": self.approval,
        }


@dataclass
class TurnOutcome:
    reply: str
    reply_source: str  # "provider" | "system"
    actions: list[ActionRecord] = field(default_factory=list)
    partial: bool = False
    error_code: str | None = None
    provider_calls: int = 0


class Orchestrator:
    def __init__(
        self,
        *,
        settings: Settings,
        db: Database,
        registry: ToolRegistry,
        provider: Provider,
        audit: AuditLog,
        approvals: ApprovalService,
        budget: DailyBudget,
        clock: Clock,
    ) -> None:
        self.settings = settings
        self.db = db
        self.registry = registry
        self.provider = provider
        self.audit = audit
        self.approvals = approvals
        self.budget = budget
        self.clock = clock

    async def run_turn(
        self,
        *,
        session_id: str,
        request_id: str,
        user_message: str,
        history: list[ChatMessage],
        idempotency_key: str | None,
    ) -> TurnOutcome:
        settings = self.settings
        deadline = time.monotonic() + settings.request_deadline_s
        lang = detect_language(user_message)
        turn = TurnContext(direct_user_message=True, untrusted_content_in_context=False)
        tools = tuple(self.registry.schemas())
        actions: list[ActionRecord] = []
        results: list[ToolResult] = []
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
                )
                provider_calls += 1
                response = await self._call_provider(
                    request, min(settings.provider_timeout_s, remaining), request_id
                )
            except ProviderFailure as failure:
                if actions:  # never hide side effects that already happened
                    return TurnOutcome(
                        reply=t(lang, "provider_failed_partial", code=failure.code),
                        reply_source="system",
                        actions=actions,
                        partial=True,
                        error_code=failure.code,
                        provider_calls=provider_calls,
                    )
                raise

            if not response.tool_calls:
                return TurnOutcome(
                    reply=(response.text or "").strip(),
                    reply_source="provider",
                    actions=actions,
                    provider_calls=provider_calls,
                )

            if round_no >= settings.max_tool_rounds:
                self.audit.record(event_type="loop_limit", status="stopped", request_id=request_id,
                                  error_code="max_tool_rounds")
                return TurnOutcome(
                    reply=t(lang, "partial"),
                    reply_source="system",
                    actions=actions,
                    partial=True,
                    error_code="max_tool_rounds",
                    provider_calls=provider_calls,
                )

            for index, call in enumerate(response.tool_calls):
                if index >= settings.max_calls_per_round:
                    record = self._deny(call, round_no, "too_many_calls", request_id)
                else:
                    record = self._handle_call(
                        call, round_no, index, session_id, request_id, idempotency_key, turn, lang
                    )
                actions.append(record)
                results.append(
                    ToolResult(
                        call_id=record.call_id,
                        name=record.tool,
                        arguments=call.arguments if isinstance(call.arguments, dict) else {},
                        status=record.status,  # type: ignore[arg-type]
                        output=record.result,
                        error_code=record.error_code,
                        approval=record.approval,
                    )
                )

        raise AssertionError("unreachable")  # pragma: no cover

    async def _call_provider(
        self, request: ProviderRequest, timeout: float, request_id: str
    ) -> ProviderResponse:
        provider = self.provider
        if provider.external:
            try:
                self.budget.reserve()
            except BudgetExceeded:
                self.audit.record(event_type="budget_blocked", status="denied", request_id=request_id,
                                  provider=provider.name, external=True, error_code="budget_exhausted")
                raise ProviderFailure("budget_exhausted", http_status=429) from None
        try:
            response = await asyncio.wait_for(provider.complete(request), timeout=timeout)
        except TimeoutError:
            self._audit_provider(request_id, "timeout", "provider_timeout")
            raise ProviderFailure("provider_timeout") from None
        except ProviderError as exc:
            self._audit_provider(request_id, "error", safe_name(exc.code))
            raise ProviderFailure("provider_error") from None
        except Exception:
            log.exception("provider %s raised an unexpected error", provider.name)
            self._audit_provider(request_id, "error", "provider_error")
            raise ProviderFailure("provider_error") from None

        if not isinstance(response, ProviderResponse) or not all(
            isinstance(call, ToolCall) for call in response.tool_calls
        ):
            self._audit_provider(request_id, "error", "malformed_response")
            raise ProviderFailure("provider_error")
        self._audit_provider(request_id, "ok", None)
        if provider.external:
            self.budget.record_tokens(response.input_tokens, response.output_tokens)
        return response

    def _audit_provider(self, request_id: str, status: str, error_code: str | None) -> None:
        self.audit.record(
            event_type="provider_call",
            status=status,
            request_id=request_id,
            provider=self.provider.name,
            external=self.provider.external,
            error_code=error_code,
        )

    def _deny(self, call: ToolCall, round_no: int, reason: str, request_id: str) -> ActionRecord:
        name = call.name if isinstance(call.name, str) else "invalid_name"
        self.audit.record(event_type="tool_call", status="denied", request_id=request_id,
                          tool=name, error_code=reason)
        return ActionRecord(call_id=str(call.id), tool=safe_name(name) or "invalid_name",
                            status="denied", round=round_no, error_code=reason)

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
    ) -> ActionRecord:
        verdict = evaluate(call.name, call.arguments, self.registry, turn)
        if verdict.decision is Decision.DENY:
            return self._deny(call, round_no, verdict.reason, request_id)
        spec, args = verdict.spec, verdict.args
        assert spec is not None and args is not None

        if verdict.decision is Decision.CONFIRM:
            try:
                approval = self.approvals.create(
                    session_id=session_id, request_id=request_id, spec=spec, args=args, lang=lang
                )
            except ToolError as exc:
                self.audit.record(event_type="tool_call", status="error", request_id=request_id,
                                  tool=spec.name, error_code=exc.code)
                return ActionRecord(call.id, spec.name, "error", round_no, error_code=exc.code)
            self.audit.record(event_type="tool_call", status="pending_approval", request_id=request_id,
                              tool=spec.name)
            return ActionRecord(call.id, spec.name, "pending_approval", round_no, approval=approval)

        key = None
        if spec.mutating and idempotency_key:
            key = f"{idempotency_key}:{round_no}:{index}"
        try:
            output = execute_tool(
                self.db, spec, args,
                settings=self.settings, clock=self.clock, session_id=session_id, idempotency_key=key,
            )
        except ToolError as exc:
            self.audit.record(event_type="tool_call", status="error", request_id=request_id,
                              tool=spec.name, error_code=exc.code)
            return ActionRecord(call.id, spec.name, "error", round_no, error_code=exc.code)
        except Exception:
            log.exception("tool %s failed unexpectedly", spec.name)
            self.audit.record(event_type="tool_call", status="error", request_id=request_id,
                              tool=spec.name, error_code="tool_failed")
            return ActionRecord(call.id, spec.name, "error", round_no, error_code="tool_failed")
        self.audit.record(event_type="tool_call", status="ok", request_id=request_id, tool=spec.name)
        return ActionRecord(call.id, spec.name, "ok", round_no, result=output)
