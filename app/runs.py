"""Task execution runs (0.3): a state machine and an execution timeline per user request.

    pending -> planning -> executing <-> verifying -> completed
                    \\          \\-> awaiting_approval -> executing ...
                     \\-> failed / cancelled (from any non-terminal state)

A run is "completed" only after every executed action returned a tool result; an action that needs approval
keeps the run in awaiting_approval until the owner decides. The timeline (run_events) is what the UI shows.
"""

from __future__ import annotations

import json
from typing import Any

from .db import Database
from .util import Clock, iso

STATES = ("pending", "planning", "awaiting_approval", "executing", "verifying", "completed", "failed", "cancelled")
TERMINAL = frozenset({"completed", "failed", "cancelled"})
TRANSITIONS: dict[str, frozenset[str]] = {
    "pending": frozenset({"planning", "failed", "cancelled"}),
    "planning": frozenset({"executing", "completed", "failed", "cancelled"}),
    "executing": frozenset({"executing", "verifying", "awaiting_approval", "completed", "failed", "cancelled"}),
    "verifying": frozenset({"executing", "awaiting_approval", "completed", "failed", "cancelled"}),
    "awaiting_approval": frozenset({"executing", "completed", "failed", "cancelled"}),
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
        """At startup: runs that were in flight when the process stopped can never finish."""
        now = iso(self._clock())
        with self._db.transaction() as conn:
            cur = conn.execute("UPDATE runs SET state = 'failed', error_code = 'interrupted', finished_at = ?,"
                               " updated_at = ? WHERE state IN ('pending', 'planning', 'executing', 'verifying')",
                               (now, now))
        return cur.rowcount

    @staticmethod
    def _public(row: Any) -> dict[str, Any]:
        return {
            "id": row["id"], "state": row["state"], "goal": row["goal"],
            "plan": json.loads(row["plan_json"]) if row["plan_json"] else None,
            "input_mode": row["input_mode"], "language": row["language"], "error_code": row["error_code"],
            "action_count": row["action_count"], "created_at": row["created_at"], "updated_at": row["updated_at"],
            "finished_at": row["finished_at"], "request_id": row["request_id"],
        }
