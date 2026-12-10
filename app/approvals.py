"""Approval protocol for protected actions (blueprint section 06).

A pending action has a random ID, immutable normalized arguments (with a hash), session binding,
an expiry and one-time use. Only an authenticated UI confirmation (cookie + CSRF + origin) for the
same session can execute it. Stale, altered, replayed and foreign approvals are rejected.
"""

from __future__ import annotations

import hmac
import json
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from .audit import AuditLog
from .config import Settings
from .db import Database
from .errors import AppError
from .i18n import t
from .policy import Permission
from .providers.base import ToolResult
from .replies import format_tool_result
from .tools.registry import ToolArgs, ToolContext, ToolError, ToolRegistry, ToolSpec
from .util import Clock, canonical_json, iso, new_approval_id, parse_iso, sha256_hex


def _args_json(args: ToolArgs) -> str:
    return canonical_json(args.model_dump(mode="json"))


def _args_hash(tool: str, args_json: str) -> str:
    return sha256_hex(tool + "\n" + args_json)


@dataclass(frozen=True)
class ApprovalOutcome:
    approval_id: str
    session_id: str
    tool: str
    status: str  # approved | rejected
    action_status: str  # ok | error | rejected
    output: dict[str, Any] | None
    error_code: str | None
    reply: str


class ApprovalService:
    def __init__(
        self, db: Database, registry: ToolRegistry, settings: Settings, audit: AuditLog, clock: Clock
    ) -> None:
        self._db = db
        self._registry = registry
        self._settings = settings
        self._audit = audit
        self._clock = clock

    def create(
        self,
        *,
        session_id: str,
        request_id: str,
        spec: ToolSpec,
        args: ToolArgs,
        lang: str,
        reason: str = "confirmation_required",
    ) -> dict[str, Any]:
        """Create a pending action. Raises ToolError if the target does not exist."""
        args_json = _args_json(args)
        now = self._clock()
        expires = now + timedelta(seconds=self._settings.approval_ttl_s)
        approval_id = new_approval_id()
        with self._db.transaction() as conn:
            ctx = ToolContext(conn=conn, settings=self._settings, clock=self._clock, session_id=session_id)
            if spec.summarize is not None:
                summary = spec.summarize(ctx, args, lang)
            else:  # an ALLOW_WITH_INTENT tool escalated by a guard or by untrusted context
                summary = t(lang, "summary_generic", tool=spec.name, args=args_json)
            label = t(lang, f"label_{reason}", default="")
            if label:
                summary = f"{label}: {summary}"
            conn.execute(
                "INSERT INTO pending_actions (id, session_id, request_id, tool, args_json, args_hash,"
                " summary, lang, status, created_at, expires_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?)",
                (
                    approval_id,
                    session_id,
                    request_id,
                    spec.name,
                    args_json,
                    _args_hash(spec.name, args_json),
                    summary,
                    lang,
                    iso(now),
                    iso(expires),
                ),
            )
        return {"id": approval_id, "summary": summary, "expires_at": iso(expires), "tool": spec.name,
                "reason": reason}

    def decide(
        self, *, approval_id: str, session_id: str, decision: str, request_id: str
    ) -> ApprovalOutcome:
        expired = False
        refusal: AppError | None = None
        outcome: ApprovalOutcome | None = None

        with self._db.transaction() as conn:
            row = conn.execute("SELECT * FROM pending_actions WHERE id = ?", (approval_id,)).fetchone()
            if row is None:
                refusal = AppError(404, "approval_not_found")
            elif not hmac.compare_digest(row["session_id"].encode(), session_id.encode()):
                refusal = AppError(403, "approval_foreign")
            elif row["status"] != "pending":
                refusal = AppError(409, "approval_already_used")
            elif self._clock() >= parse_iso(row["expires_at"]):
                conn.execute(
                    "UPDATE pending_actions SET status = 'expired', decided_at = ? WHERE id = ?",
                    (iso(self._clock()), approval_id),
                )
                expired = True
            elif not hmac.compare_digest(
                _args_hash(row["tool"], row["args_json"]).encode(), row["args_hash"].encode()
            ):
                refusal = AppError(409, "approval_tampered")
            else:
                spec = self._registry.get(row["tool"])
                if spec is None or spec.permission is Permission.DENY:
                    refusal = AppError(409, "approval_invalid")
                else:
                    outcome = self._apply(conn, row, spec, decision)

        tool_name = row["tool"] if row is not None else None
        if expired:
            self._audit.record(event_type="approval_decision", status="refused", request_id=request_id,
                               tool=tool_name, error_code="approval_expired")
            raise AppError(409, "approval_expired")
        if refusal is not None:
            self._audit.record(event_type="approval_decision", status="refused", request_id=request_id,
                               tool=tool_name, error_code=refusal.code)
            raise refusal
        assert outcome is not None
        self._audit.record(event_type="approval_decision", status=outcome.status, request_id=request_id,
                           tool=outcome.tool)
        if outcome.status == "approved":
            self._audit.record(event_type="tool_call", status=outcome.action_status, request_id=request_id,
                               tool=outcome.tool, error_code=outcome.error_code)
        return outcome

    def _apply(self, conn, row, spec: ToolSpec, decision: str) -> ApprovalOutcome:  # type: ignore[no-untyped-def]
        new_status = "approved" if decision == "approve" else "rejected"
        cur = conn.execute(
            "UPDATE pending_actions SET status = ?, decided_at = ? WHERE id = ? AND status = 'pending'",
            (new_status, iso(self._clock()), row["id"]),
        )
        if cur.rowcount != 1:  # lost a race with a concurrent decision
            raise AppError(409, "approval_already_used")
        lang = row["lang"]
        if new_status == "rejected":
            return ApprovalOutcome(row["id"], row["session_id"], spec.name, "rejected", "rejected",
                                   None, None, t(lang, "rejected"))

        args = spec.args_model.model_validate(json.loads(row["args_json"]))
        ctx = ToolContext(conn=conn, settings=self._settings, clock=self._clock, session_id=row["session_id"],
                          approved=True)
        conn.execute("SAVEPOINT tool_exec")
        try:
            output = spec.handler(ctx, args)
            conn.execute("RELEASE SAVEPOINT tool_exec")
            status, error_code = "ok", None
        except ToolError as exc:
            conn.execute("ROLLBACK TO SAVEPOINT tool_exec")
            conn.execute("RELEASE SAVEPOINT tool_exec")
            output, status, error_code = None, "error", exc.code
        result = ToolResult(
            call_id=row["id"], name=spec.name, arguments=args.model_dump(mode="json"),
            status=status, output=output, error_code=error_code,  # type: ignore[arg-type]
        )
        return ApprovalOutcome(row["id"], row["session_id"], spec.name, "approved", status, output,
                               error_code, format_tool_result(lang, result))
