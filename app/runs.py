"""Task execution runs: a state machine, an execution timeline and (0.4) the persisted engine state.

    pending -> planning -> executing <-> verifying -> completed
                    \\          \\-> awaiting_approval -> executing ...   (resumed automatically after decisions)
                     \\          \\-> paused -> executing ...              (pause, deadline, restart; resumed by the owner)
                      \\-> failed / cancelled (from any non-terminal state)

0.5: cancellation has two phases. Cancel/STOP moves a run to `stopping` (requested); it becomes `cancelled` only
when every worker of the run has really ended (confirmed). The lifecycle state says whether a run is still going;
the separate `outcome` field says whether the owner's objective was achieved (COMPLETED, PARTIALLY_COMPLETED,
FAILED, BLOCKED, CANCELLED, UNKNOWN_OUTCOME) - a successful tool call alone never makes a run COMPLETED.
An action that needs approval keeps the run in awaiting_approval until the owner decides. The timeline (run_events) is what the UI shows;
`engine_json` is everything needed to continue the run after an approval, a pause or an application restart.
"""

from __future__ import annotations

import json
from typing import Any

from .db import Database
from .util import Clock, iso

STATES = ("pending", "planning", "awaiting_approval", "executing", "verifying", "paused", "stopping", "completed",
          "failed", "cancelled")
OUTCOMES = ("COMPLETED", "PARTIALLY_COMPLETED", "FAILED", "BLOCKED", "CANCELLED", "UNKNOWN_OUTCOME")
TERMINAL = frozenset({"completed", "failed", "cancelled"})
TRANSITIONS: dict[str, frozenset[str]] = {
    "pending": frozenset({"planning", "failed", "cancelled", "stopping"}),
    "planning": frozenset({"executing", "paused", "completed", "failed", "cancelled", "stopping"}),
    "executing": frozenset({"executing", "verifying", "awaiting_approval", "paused", "completed", "failed",
                            "cancelled", "stopping"}),
    "verifying": frozenset({"executing", "awaiting_approval", "paused", "completed", "failed", "cancelled",
                            "stopping"}),
    "awaiting_approval": frozenset({"executing", "paused", "completed", "failed", "cancelled", "stopping"}),
    "paused": frozenset({"executing", "planning", "failed", "cancelled", "stopping"}),
    "stopping": frozenset({"cancelled"}),  # only a confirmed end of all workers leaves 'stopping'
    "completed": frozenset(),
    "failed": frozenset(),
    "cancelled": frozenset(),
}


class InvalidTransition(Exception):
    pass


class RunStore:
    def __init__(self, db: Database, clock: Clock) -> None:
        self._db = db
        self._clock = clock

    def create(self, run_id: str, *, session_id: str | None, request_id: str | None, goal: str,
               input_mode: str = "text", language: str | None = None) -> None:
        now = iso(self._clock())
        with self._db.transaction() as conn:
            conn.execute(
                "INSERT INTO runs (id, session_id, request_id, state, goal, input_mode, language, created_at,"
                " updated_at) VALUES (?, ?, ?, 'pending', ?, ?, ?, ?, ?)",
                (run_id, session_id, request_id, goal[:300], input_mode, language, now, now),
            )
            conn.execute("INSERT INTO run_events (run_id, ts, kind, state) VALUES (?, ?, 'state', 'pending')",
                         (run_id, now))

    def state(self, run_id: str) -> str | None:
        with self._db.read() as conn:
            row = conn.execute("SELECT state FROM runs WHERE id = ?", (run_id,)).fetchone()
        return row["state"] if row else None

    def transition(self, run_id: str, new_state: str, *, error_code: str | None = None,
                   strict: bool = True) -> bool:
        if new_state not in STATES:
            raise InvalidTransition(new_state)
        now = iso(self._clock())
        with self._db.transaction() as conn:
            row = conn.execute("SELECT state FROM runs WHERE id = ?", (run_id,)).fetchone()
            if row is None:
                return False
            current = row["state"]
            if current == new_state and new_state != "executing":
                return True
            if new_state not in TRANSITIONS[current]:
                if strict:
                    raise InvalidTransition(f"{current}->{new_state}")
                return False
            finished = now if new_state in TERMINAL else None
            conn.execute("UPDATE runs SET state = ?, updated_at = ?, finished_at = COALESCE(?, finished_at),"
                         " error_code = COALESCE(?, error_code) WHERE id = ?",
                         (new_state, now, finished, error_code, run_id))
            if current != new_state:
                conn.execute("INSERT INTO run_events (run_id, ts, kind, state, status) VALUES (?, ?, 'state', ?, ?)",
                             (run_id, now, new_state, error_code))
        return True

    def event(self, run_id: str | None, kind: str, *, agent: str | None = None, tool: str | None = None,
              status: str | None = None, detail: Any = None, count_action: bool = False) -> None:
        if not run_id:
            return
        text = None
        if detail is not None:
            text = detail if isinstance(detail, str) else json.dumps(detail, ensure_ascii=False, default=str)
            text = text[:2000]
        with self._db.transaction() as conn:
            conn.execute(
                "INSERT INTO run_events (run_id, ts, kind, agent, tool, status, detail)"
                " SELECT ?, ?, ?, ?, ?, ?, ? WHERE EXISTS (SELECT 1 FROM runs WHERE id = ?)",
                (run_id, iso(self._clock()), kind, agent, tool, status, text, run_id),
            )
            if count_action:
                conn.execute("UPDATE runs SET action_count = action_count + 1 WHERE id = ?", (run_id,))

    def set_plan(self, run_id: str | None, plan: dict[str, Any]) -> None:
        if not run_id:
            return
        with self._db.transaction() as conn:
            conn.execute("UPDATE runs SET plan_json = ?, updated_at = ? WHERE id = ?",
                         (json.dumps(plan, ensure_ascii=False), iso(self._clock()), run_id))
        self.event(run_id, "plan", detail=plan)

    def expire_approvals(self, run_id: str) -> int:
        """Pending approvals of a run whose time ran out become 'expired' (they can never be executed)."""
        now = iso(self._clock())
        with self._db.transaction() as conn:
            cur = conn.execute("UPDATE pending_actions SET status = 'expired', decided_at = ? WHERE run_id = ? AND"
                               " status = 'pending' AND expires_at <= ?", (now, run_id, now))
        return cur.rowcount

    def pending_approvals(self, run_id: str) -> int:
        with self._db.read() as conn:
            return int(conn.execute("SELECT COUNT(*) FROM pending_actions WHERE run_id = ? AND status = 'pending'",
                                    (run_id,)).fetchone()[0])

    def get(self, run_id: str, *, session_id: str | None = None) -> dict[str, Any] | None:
        with self._db.read() as conn:
            row = conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
            if row is None or (session_id is not None and row["session_id"] not in (session_id, None)):
                return None
            events = conn.execute("SELECT ts, kind, state, agent, tool, status, detail FROM run_events"
                                  " WHERE run_id = ? ORDER BY id", (run_id,)).fetchall()
            approvals = conn.execute("SELECT id, tool, summary, status, expires_at, preview_json FROM pending_actions"
                                     " WHERE run_id = ? ORDER BY created_at", (run_id,)).fetchall()
        return {
            **self._public(row),
            "events": [dict(e) for e in events],
            "approvals": [{**{k: a[k] for k in ("id", "tool", "summary", "status", "expires_at")},
                           "preview": json.loads(a["preview_json"]) if a["preview_json"] else None} for a in approvals],
        }

    def recent(self, session_id: str | None, limit: int = 20) -> list[dict[str, Any]]:
        with self._db.read() as conn:
            rows = conn.execute("SELECT * FROM runs WHERE session_id = ? OR ? IS NULL ORDER BY created_at DESC,"
                                " rowid DESC LIMIT ?", (session_id, session_id, limit)).fetchall()
        return [self._public(r) for r in rows]

    def active(self, session_id: str) -> dict[str, Any] | None:
        with self._db.read() as conn:
            row = conn.execute("SELECT id FROM runs WHERE session_id = ? AND state NOT IN ('completed', 'failed',"
                               " 'cancelled') ORDER BY created_at DESC, rowid DESC LIMIT 1", (session_id,)).fetchone()
        return self.get(row["id"]) if row else None

    def fail_stale(self) -> int:
        """At startup: runs that were in flight when the process stopped. Runs with a saved engine state are
        paused (the owner can resume them); runs without one can never finish and fail. Runs that were stopping are
        cancelled: the process that ran their workers has ended, so the stop is confirmed."""
        now = iso(self._clock())
        with self._db.transaction() as conn:
            for row in conn.execute("SELECT id FROM runs WHERE state = 'stopping'").fetchall():
                conn.execute("UPDATE runs SET state = 'cancelled', cancel_confirmed_at = ?, finished_at = ?,"
                             " updated_at = ?, outcome = COALESCE(outcome, 'CANCELLED') WHERE id = ?",
                             (now, now, now, row["id"]))
                conn.execute("INSERT INTO run_events (run_id, ts, kind, state, status) VALUES (?, ?, 'state',"
                             " 'cancelled', 'confirmed_process_ended')", (row["id"], now))
            stale = conn.execute("SELECT id, engine_json FROM runs WHERE state IN ('pending', 'planning',"
                                 " 'executing', 'verifying')").fetchall()
            for row in stale:
                if row["engine_json"]:
                    conn.execute("UPDATE runs SET state = 'paused', paused_reason = 'interrupted', pause_requested = 0,"
                                 " updated_at = ? WHERE id = ?", (now, row["id"]))
                    conn.execute("INSERT INTO run_events (run_id, ts, kind, state, status) VALUES (?, ?, 'state',"
                                 " 'paused', 'interrupted')", (row["id"], now))
                else:
                    conn.execute("UPDATE runs SET state = 'failed', error_code = 'interrupted', finished_at = ?,"
                                 " updated_at = ? WHERE id = ?", (now, now, row["id"]))
            conn.execute("UPDATE runs SET pause_requested = 0 WHERE pause_requested = 1 AND state IN ('paused',"
                         " 'completed', 'failed', 'cancelled')")
        return len(stale)

    # ------------------------------------------------------------------ 0.4: engine persistence
    def save_engine(self, run_id: str, state: dict[str, Any], *, provider_calls: int | None = None,
                    tokens: int | None = None, rounds: int | None = None) -> None:
        with self._db.transaction() as conn:
            conn.execute("UPDATE runs SET engine_json = ?, updated_at = ?, provider_calls = COALESCE(?, provider_calls),"
                         " tokens = COALESCE(?, tokens), rounds = COALESCE(?, rounds) WHERE id = ?",
                         (json.dumps(state, ensure_ascii=False, default=str), iso(self._clock()), provider_calls,
                          tokens, rounds, run_id))

    def load_engine(self, run_id: str) -> dict[str, Any] | None:
        with self._db.read() as conn:
            row = conn.execute("SELECT engine_json FROM runs WHERE id = ?", (run_id,)).fetchone()
        return json.loads(row["engine_json"]) if row and row["engine_json"] else None

    def set_report(self, run_id: str, report: dict[str, Any]) -> None:
        with self._db.transaction() as conn:
            conn.execute("UPDATE runs SET report_json = ?, updated_at = ? WHERE id = ?",
                         (json.dumps(report, ensure_ascii=False, default=str), iso(self._clock()), run_id))

    def request_pause(self, run_id: str) -> bool:
        with self._db.transaction() as conn:
            cur = conn.execute("UPDATE runs SET pause_requested = 1, updated_at = ? WHERE id = ? AND state IN"
                               " ('planning', 'executing', 'verifying')", (iso(self._clock()), run_id))
        return cur.rowcount == 1

    def pause_requested(self, run_id: str | None) -> bool:
        if not run_id:
            return False
        with self._db.read() as conn:
            row = conn.execute("SELECT pause_requested FROM runs WHERE id = ?", (run_id,)).fetchone()
        return bool(row and row["pause_requested"])

    def pause(self, run_id: str, reason: str) -> bool:
        ok = self.transition(run_id, "paused", error_code=None, strict=False)
        with self._db.transaction() as conn:
            conn.execute("UPDATE runs SET paused_reason = ?, pause_requested = 0 WHERE id = ?", (reason, run_id))
        self.event(run_id, "paused", status=reason)
        return ok

    def mark_resumed(self, run_id: str, reason: str) -> None:
        with self._db.transaction() as conn:
            conn.execute("UPDATE runs SET resume_count = resume_count + 1, paused_reason = NULL, pause_requested = 0,"
                         " updated_at = ? WHERE id = ?", (iso(self._clock()), run_id))
        self.event(run_id, "resumed", status=reason)

    # ------------------------------------------------------------------ 0.5: two-phase cancellation, outcomes
    def request_cancel(self, run_id: str, reason: str) -> bool:
        """Phase 1: cancellation requested. The run shows 'stopping' until its workers have really ended."""
        now = iso(self._clock())
        if self.state(run_id) in TERMINAL or self.state(run_id) == "stopping":
            return False
        moved = self.transition(run_id, "stopping", error_code=reason, strict=False)
        with self._db.transaction() as conn:
            conn.execute("UPDATE runs SET cancel_requested_at = COALESCE(cancel_requested_at, ?) WHERE id = ?",
                         (now, run_id))
        if moved:
            self.event(run_id, "cancel_requested", status=reason)
        return moved

    def confirm_cancel(self, run_id: str, *, detail: Any = None) -> bool:
        """Phase 2: every worker of the run has ended (thread joined / process reaped)."""
        now = iso(self._clock())
        if self.state(run_id) != "stopping":
            return False
        with self._db.transaction() as conn:
            conn.execute("UPDATE runs SET cancel_confirmed_at = ?, outcome = COALESCE(outcome, 'CANCELLED')"
                         " WHERE id = ?", (now, run_id))
        ok = self.transition(run_id, "cancelled", strict=False)
        self.event(run_id, "cancel_confirmed", status="confirmed", detail=detail)
        return ok

    def set_outcome(self, run_id: str, outcome: str, detail: dict[str, Any]) -> None:
        if outcome not in OUTCOMES:
            raise ValueError(outcome)
        with self._db.transaction() as conn:
            conn.execute("UPDATE runs SET outcome = ?, outcome_json = ?, updated_at = ? WHERE id = ?",
                         (outcome, json.dumps(detail, ensure_ascii=False, default=str)[:60_000], iso(self._clock()),
                          run_id))
        self.event(run_id, "outcome", status=outcome, detail={k: detail.get(k) for k in ("reason", "unfinished")
                                                                if k in detail})

    def row(self, run_id: str) -> dict[str, Any] | None:
        with self._db.read() as conn:
            row = conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
        return dict(row) if row else None

    @staticmethod
    def _public(row: Any) -> dict[str, Any]:
        return {
            "id": row["id"], "state": row["state"], "goal": row["goal"],
            "plan": json.loads(row["plan_json"]) if row["plan_json"] else None,
            "input_mode": row["input_mode"], "language": row["language"], "error_code": row["error_code"],
            "action_count": row["action_count"], "created_at": row["created_at"], "updated_at": row["updated_at"],
            "finished_at": row["finished_at"], "request_id": row["request_id"],
            "paused_reason": row["paused_reason"], "resume_count": row["resume_count"],
            "provider_calls": row["provider_calls"], "tokens": row["tokens"], "rounds": row["rounds"],
            "resumable": row["state"] in ("paused", "awaiting_approval") and bool(row["engine_json"]),
            "report": json.loads(row["report_json"]) if row["report_json"] else None,
            "outcome": row["outcome"],
            "outcome_detail": json.loads(row["outcome_json"]) if row["outcome_json"] else None,
            "cancel_requested_at": row["cancel_requested_at"], "cancel_confirmed_at": row["cancel_confirmed_at"],
        }
