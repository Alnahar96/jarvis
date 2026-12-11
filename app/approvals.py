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
        self.hub: Any = None  # 0.3 ServiceHub (set by create_app)

    def create(
        self,
        *,
        session_id: str,
        request_id: str,
        spec: ToolSpec,
        args: ToolArgs,
        lang: str,
        reason: str = "confirmation_required",
        run_id: str | None = None,
        external_provider: bool = False,
    ) -> dict[str, Any]:
        """Create a pending action. Raises ToolError if the target does not exist (or its plan is invalid)."""
        args_json = _args_json(args)
        now = self._clock()
        expires = now + timedelta(seconds=self._settings.approval_ttl_s)
        approval_id = new_approval_id()
        preview = None
        if spec.preview is not None:  # e.g. the exact list of file operations, computed before anything changes
            pctx = ToolContext(conn=None, settings=self._settings, clock=self._clock, session_id=session_id,
                               services=self.hub, run_id=run_id, lang=lang, db=self._db,
                               external_provider=external_provider)
            preview = spec.preview(pctx, args, lang)
        if spec.transactional:
            summary = None
        else:
            sctx = ToolContext(conn=None, settings=self._settings, clock=self._clock, session_id=session_id,
                               services=self.hub, run_id=run_id, lang=lang, db=self._db)
            summary = self._summary(sctx, spec, args, lang, args_json, reason)
        with self._db.transaction() as conn:
            if summary is None:
                ctx = ToolContext(conn=conn, settings=self._settings, clock=self._clock, session_id=session_id,
                                  services=self.hub, run_id=run_id, lang=lang, db=self._db)
                summary = self._summary(ctx, spec, args, lang, args_json, reason)
            conn.execute(
                "INSERT INTO pending_actions (id, session_id, request_id, tool, args_json, args_hash,"
                " summary, lang, status, created_at, expires_at, run_id, preview_json, reason)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?, ?, ?)",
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
                    run_id,
                    json.dumps(preview, ensure_ascii=False, default=str) if preview is not None else None,
                    reason,
                ),
            )
        public = {"id": approval_id, "summary": summary, "expires_at": iso(expires), "tool": spec.name,
                  "reason": reason}
        if preview is not None:
            public["preview"] = preview
        if self.hub is not None and run_id:
            self.hub.runs.event(run_id, "approval_requested", tool=spec.name, status="pending",
                                detail={"approval": approval_id, "reason": reason})
        return public

    @staticmethod
    def _summary(ctx: ToolContext, spec: ToolSpec, args: ToolArgs, lang: str, args_json: str, reason: str) -> str:
        if spec.summarize is not None:
            summary = spec.summarize(ctx, args, lang)
        else:  # an ALLOW_WITH_INTENT tool escalated by a guard or by untrusted context
            summary = t(lang, "summary_generic", tool=spec.name, args=args_json[:300])
        label = t(lang, f"label_{reason.split(':')[0]}", default="")
        if label:
            summary = f"{label}: {summary}"
        return summary

    def decide(
        self, *, approval_id: str, session_id: str, decision: str, request_id: str
    ) -> ApprovalOutcome:
        expired = False
        refusal: AppError | None = None
        outcome: ApprovalOutcome | None = None
        deferred: Any = None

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
                elif not spec.transactional:
                    deferred = self._claim(conn, row, decision)  # mark decided; execute outside the transaction
                    outcome = None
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
        if deferred is not None:
            outcome = self._execute_deferred(deferred, request_id)
        assert outcome is not None
        self._store_result(outcome)
        self._update_run(row, outcome)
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
                          approved=True, services=self.hub, db=self._db, lang=row["lang"])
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

    # ------------------------------------------------------------------ 0.3: tools outside DB transactions
    def _claim(self, conn: Any, row: Any, decision: str) -> dict[str, Any]:
        new_status = "approved" if decision == "approve" else "rejected"
        cur = conn.execute("UPDATE pending_actions SET status = ?, decided_at = ? WHERE id = ? AND status = 'pending'",
                           (new_status, iso(self._clock()), row["id"]))
        if cur.rowcount != 1:
            raise AppError(409, "approval_already_used")
        return {**dict(row), "new_status": new_status}

    def _execute_deferred(self, row: dict[str, Any], request_id: str) -> ApprovalOutcome:
        from .tools.executor import execute_tool

        spec = self._registry.get(row["tool"])
        assert spec is not None
        lang = row["lang"]
        if row["new_status"] == "rejected":
            return ApprovalOutcome(row["id"], row["session_id"], spec.name, "rejected", "rejected", None, None,
                                   t(lang, "rejected"))
        args = spec.args_model.model_validate(json.loads(row["args_json"]))
        preview = json.loads(row["preview_json"]) if row.get("preview_json") else None
        run_id = row.get("run_id")
        hub = self.hub
        token = hub.stop.token(f"{run_id or 'approval'}:{row['id']}") if hub is not None else None
        if hub is not None and run_id:
            hub.runs.transition(run_id, "executing", strict=False)
        from .execution import OpContext, fault

        op_id = f"op_ap_{row['id']}"
        journal = hub.journal if hub is not None else None
        ctx = OpContext(op_id=op_id, tool=spec.name, run_id=run_id, token=token, journal=journal)
        ident = self.identity(spec.name, row["args_json"])
        try:
            if spec.automation and hub is not None and hub.stop.latched:
                raise ToolError("emergency_stop_active")
            if journal is not None:  # 0.5: durable operation record before anything runs
                journal.start(op_id, run_id=run_id, tool=spec.name, signature=None, mutating=spec.mutating,
                              approval_id=row["id"], identity=ident)
            if hub is not None and hub.workers is not None:
                with hub.workers.inline(ctx):
                    output = execute_tool(self._db, spec, args, settings=self._settings, clock=self._clock,
                                          session_id=row["session_id"], services=hub, request_id=request_id,
                                          run_id=run_id, cancel=token, lang=lang, approved=True, preview=preview)
            else:
                output = execute_tool(self._db, spec, args, settings=self._settings, clock=self._clock,
                                      session_id=row["session_id"], services=hub, request_id=request_id, run_id=run_id,
                                      cancel=token, lang=lang, approved=True, preview=preview)
            fault("before_success_record", spec.name)
            if journal is not None:
                journal.finish(op_id, "succeeded", result=output)
                if (row.get("reason") or "").startswith("uncertain_"):
                    self._settle_uncertain(ident, by=op_id, approved_after=row.get("created_at"))
            status, error_code = "ok", None
        except ToolError as exc:
            output, status, error_code = None, "error", exc.code
            if journal is not None:
                effects = journal.effects(op_id)
                started = [e for e in effects if e["status"] in ("done", "intent")]
                # 0.5.1: the uncertainty is recorded on the operation itself (0.5.0 only renamed the error code),
                # so the resource-bound guard and the outcome see it after a restart too
                detail = ({"outcome": "unknown" if any(e["status"] == "intent" for e in started) else "partial"}
                          if (started and spec.mutating) else None)
                journal.finish(op_id, "cancelled" if exc.code in ("cancelled", "emergency_stop") else "failed",
                               error_code=exc.code, result=detail)
                if detail is not None:
                    error_code = "interrupted_partially_done"
        finally:
            if hub is not None and token is not None:
                hub.stop.release(token.run_id or "")
                if spec.category == "desktop":
                    hub.desktop.end(run_id)
        result = ToolResult(call_id=row["id"], name=spec.name, arguments=args.model_dump(mode="json"),
                            status=status, output=output, error_code=error_code)  # type: ignore[arg-type]
        return ApprovalOutcome(row["id"], row["session_id"], spec.name, "approved", status, output, error_code,
                               format_tool_result(lang, result))

    def _store_result(self, outcome: ApprovalOutcome) -> None:
        """0.4: the real outcome is kept with the approval so a resumed run can tell the model what happened."""
        if outcome.status != "approved":
            return
        body = None
        if outcome.output is not None:
            body = json.dumps(outcome.output, ensure_ascii=False, default=str)
            if len(body) > 400_000:
                body = json.dumps({"truncated": True, "note": "result too large to keep"})
        with self._db.transaction() as conn:
            conn.execute("UPDATE pending_actions SET action_status = ?, result_json = ?, error_code = ? WHERE id = ?",
                         (outcome.action_status, body, outcome.error_code, outcome.approval_id))

    # ------------------------------------------------------------------ operation identity (0.5.1)
    def identity(self, tool: str, args_json: str | None) -> Any:
        from .opident import identify

        try:
            arguments = json.loads(args_json) if args_json else {}
        except (TypeError, ValueError):
            arguments = {}
        guard = getattr(self.hub, "guard", None) if self.hub is not None else None
        return identify(tool, arguments, spec=self._registry.get(tool), guard=guard)

    def _settle_uncertain(self, ident: Any, *, by: str, approved_after: str | None) -> None:
        """The owner approved an action shown as "may already have happened" and it completed: the uncertain
        operations on the same resources that existed when the owner was asked are settled by it."""
        from .opident import any_overlap, channel_for

        journal = self.hub.journal
        channel = lambda tool: channel_for(self._registry.get(tool))  # noqa: E731
        asked = _when(approved_after)

        def known_when_asked(row: dict[str, Any]) -> bool:
            became = _when(row.get("finished_at"))
            return asked is None or (became is not None and became <= asked)

        settled = [row["op_id"] for row in journal.open_uncertain()
                   if known_when_asked(row) and any_overlap(journal.writes_of(row, channel, self.identity),
                                                            ident.writes)]
        journal.settle(settled, by)

    def run_of(self, approval_id: str) -> str | None:
        with self._db.read() as conn:
            row = conn.execute("SELECT run_id FROM pending_actions WHERE id = ?", (approval_id,)).fetchone()
        return row["run_id"] if row and row["run_id"] else None

    def _update_run(self, row: Any, outcome: ApprovalOutcome) -> None:
        """Timeline entries for a decision. Whether the run continues or ends is decided afterwards by the
        orchestrator (continue_after_decision), once no approval of the run is pending any more."""
        hub = self.hub
        run_id = row["run_id"] if row is not None and "run_id" in row.keys() else None
        if hub is None or not run_id:
            return
        runs = hub.runs
        verified = (outcome.output or {}).get("verified") if outcome.output else None
        runs.event(run_id, "approval_decided", tool=outcome.tool, status=outcome.status,
                   detail={"approval": outcome.approval_id, "result": outcome.action_status})
        if outcome.status == "approved":
            runs.transition(run_id, "executing", strict=False)
            ident = self.identity(outcome.tool, row["args_json"]) if row is not None else None
            runs.event(run_id, "tool", tool=outcome.tool, status=outcome.action_status,
                       detail={"error": outcome.error_code, "verified": verified, "after_approval": True,
                               "approval": outcome.approval_id, "op": f"op_ap_{outcome.approval_id}",
                               **(ident.event_detail() if ident is not None else {})},
                       count_action=True)
            if outcome.action_status == "ok":
                from .engine import artifacts_of

                for path in artifacts_of(outcome.tool, outcome.output):
                    runs.event(run_id, "artifact", tool=outcome.tool, status="created", detail=path)
                if verified is not None:
                    runs.transition(run_id, "verifying", strict=False)
                    runs.event(run_id, "verify", tool=outcome.tool, status="verified" if verified else "not_verified")
                    runs.transition(run_id, "executing", strict=False)


def _when(value: str | None) -> float | None:
    """ISO timestamp -> epoch seconds (formats with Z or +00:00 compare correctly)."""
    if not value:
        return None
    from datetime import datetime

    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None
