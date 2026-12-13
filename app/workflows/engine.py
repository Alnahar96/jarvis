"""Workflow engine (0.7.0): persistent task graphs with dependencies, parallelism, approvals, budgets, triggers.

Every task that does something is a JARVIS tool call and passes the central permission system (policy.evaluate):
scopes, per-tool overrides, STOP, Private mode, disabled features. On top of that:
- values passed on from earlier tasks or from a trigger (an e-mail, a webhook body, a file list) are third-party
  data: a task that uses them is "tainted" and always waits for the owner's approval, with the exact arguments;
- a task that may have changed something and was interrupted (restart, crash) is never repeated automatically:
  it waits for the owner (retry / skip / cancel). Reads and database-only changes (exactly-once via idempotency
  keys) are resumed by themselves;
- loop protection: one active run per workflow, runs per hour per workflow, task-execution budget, workflows
  cannot start workflows, approval requests expire;
- budgets: wall-clock time, model tokens and billed cost (agent tasks) per run.
"""

from __future__ import annotations

import fnmatch
import json
import logging
import secrets
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from pydantic import ValidationError

from ..util import iso
from .model import TEMPLATE, Trigger, WorkflowDef

log = logging.getLogger("jarvis.workflows")

ACTIVE_RUN = ("queued", "running", "waiting_approval", "needs_attention")
DONE_TASK = ("succeeded", "failed", "skipped", "cancelled")
NO_WORKFLOW_TOOLS = frozenset({"create_workflow", "start_workflow", "cancel_workflow_run"})
APPROVAL_TTL_S = 24 * 3600
RESULT_MAX = 100_000


class WorkflowError(Exception):
    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail[:500]


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _parse(ts: str | None) -> datetime | None:
    if not ts:
        return None
    value = datetime.fromisoformat(ts)
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def next_fire(trigger: Trigger, after: datetime, tz: ZoneInfo) -> datetime | None:
    """Next time a time-based trigger fires strictly after `after` (UTC result); None for others / past once."""
    local = after.astimezone(tz)
    if trigger.type == "once":
        at = datetime.fromisoformat(trigger.at or "")
        at = at if at.tzinfo else at.replace(tzinfo=tz)
        return at.astimezone(timezone.utc) if at > after else None
    if trigger.type == "interval":
        return after + timedelta(minutes=int(trigger.minutes or 60))
    if trigger.type in ("daily", "weekly"):
        hh, mm = (int(x) for x in (trigger.time or "00:00").split(":"))
        days = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}
        allowed = {days[d] for d in trigger.days} if trigger.type == "weekly" else set(range(7))
        for offset in range(0, 8):
            day = (local + timedelta(days=offset)).date()
            candidate = datetime(day.year, day.month, day.day, hh, mm, tzinfo=tz)
            if candidate > local and candidate.weekday() in allowed:
                return candidate.astimezone(timezone.utc)
    return None


class WorkflowEngine:
    def __init__(self, *, db: Any, registry: Any, hub: Any, settings: Any, audit: Any = None,
                 agent_runner: Callable[..., dict[str, Any]] | None = None,
                 capacity: Callable[[], int] | None = None, hidden_tools: Callable[[], frozenset[str]] | None = None,
                 clock: Callable[[], datetime] = _now, inline: bool = False) -> None:
        self.db = db
        self.registry = registry
        self.hub = hub
        self.settings = settings
        self.audit = audit
        self.agent_runner = agent_runner
        self.capacity = capacity or (lambda: 2)
        self.hidden_tools = hidden_tools or (lambda: frozenset())
        self.clock = clock
        self.inline = inline  # tests: execute tasks synchronously inside tick()
        self._pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="jarvis-workflow")
        self._running: dict[tuple[str, str], Any] = {}  # (run, task) -> future / marker
        self._lock = threading.RLock()
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._folder_seen: dict[str, set[str]] = {}
        self._last_folder_scan = 0.0
        try:
            self.tz = ZoneInfo(getattr(settings, "timezone", None) or "Europe/Berlin")
        except Exception:  # noqa: BLE001
            self.tz = ZoneInfo("UTC")

    # ================================================================== definitions (owner / approved agent)
    def save(self, definition: dict[str, Any], *, workflow_id: str | None = None, enabled: bool = True) -> dict:
        try:
            parsed = WorkflowDef.model_validate(definition)
        except ValidationError as exc:
            raise WorkflowError("invalid_workflow", "; ".join(
                f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors())[:500]) from None
        for task in parsed.tasks:
            if task.kind == "tool" and task.tool in NO_WORKFLOW_TOOLS:
                raise WorkflowError("invalid_workflow", f"task {task.id}: workflows cannot manage workflows")
            if task.kind == "tool" and self.registry.get(task.tool) is None:
                raise WorkflowError("invalid_workflow", f"task {task.id}: unknown tool {task.tool}")
        if parsed.trigger.type == "folder":
            self._folder(parsed.trigger.folder or "")  # must be an authorized folder now
        now = self.clock()
        wid = workflow_id or "wf_" + secrets.token_hex(6)
        nxt = next_fire(parsed.trigger, now, self.tz)
        body = json.dumps(parsed.model_dump(mode="json"), ensure_ascii=False)
        trig = json.dumps(parsed.trigger.model_dump(mode="json"))
        with self.db.transaction() as conn:
            if workflow_id is None:
                conn.execute("INSERT INTO workflows (id, name, definition_json, trigger_json, enabled, next_run_at,"
                             " created_at, updated_at) VALUES (?,?,?,?,?,?,?,?)",
                             (wid, parsed.name, body, trig, int(enabled), iso(nxt) if nxt else None, iso(now),
                              iso(now)))
            else:
                cur = conn.execute("UPDATE workflows SET name=?, definition_json=?, trigger_json=?, enabled=?,"
                                   " next_run_at=?, updated_at=? WHERE id=?",
                                   (parsed.name, body, trig, int(enabled), iso(nxt) if nxt else None, iso(now), wid))
                if cur.rowcount != 1:
                    raise WorkflowError("not_found")
        self._audit("workflow_saved", "ok", wid)
        return self.workflow(wid)

    def set_enabled(self, wid: str, enabled: bool) -> dict[str, Any]:
        row = self._workflow_row(wid)
        trigger = Trigger.model_validate(json.loads(row["trigger_json"]))
        nxt = next_fire(trigger, self.clock(), self.tz) if enabled else None
        with self.db.transaction() as conn:
            conn.execute("UPDATE workflows SET enabled=?, next_run_at=?, updated_at=? WHERE id=?",
                         (int(enabled), iso(nxt) if nxt else None, iso(self.clock()), wid))
        return self.workflow(wid)

    def delete(self, wid: str) -> None:
        for run in self.runs(workflow_id=wid, active_only=True):
            self.cancel_run(run["id"], "workflow_deleted")
        with self.db.transaction() as conn:
            if conn.execute("DELETE FROM workflows WHERE id = ?", (wid,)).rowcount != 1:
                raise WorkflowError("not_found")

    def _workflow_row(self, wid: str) -> Any:
        with self.db.read() as conn:
            row = conn.execute("SELECT * FROM workflows WHERE id = ?", (wid,)).fetchone()
        if row is None:
            raise WorkflowError("not_found", f"no workflow {wid}")
        return row

    def workflow(self, wid: str) -> dict[str, Any]:
        row = self._workflow_row(wid)
        definition = json.loads(row["definition_json"])
        return {"id": row["id"], "name": row["name"], "enabled": bool(row["enabled"]), "definition": definition,
                "trigger": json.loads(row["trigger_json"]), "next_run_at": row["next_run_at"],
                "last_run_at": row["last_run_at"], "updated_at": row["updated_at"]}

    def workflows(self) -> list[dict[str, Any]]:
        with self.db.read() as conn:
            ids = [r["id"] for r in conn.execute("SELECT id FROM workflows ORDER BY name").fetchall()]
        return [self.workflow(i) for i in ids]

    # ================================================================== runs
    def start(self, workflow_id: str | None = None, *, definition: dict[str, Any] | None = None,
              trigger: str = "manual", payload: Any = None) -> str:
        """Queue a run. One active run per workflow; runs per hour limited (loop protection)."""
        if workflow_id is not None:
            row = self._workflow_row(workflow_id)
            defn = WorkflowDef.model_validate(json.loads(row["definition_json"]))
            if trigger != "manual" and not row["enabled"]:
                raise WorkflowError("disabled")
            with self.db.read() as conn:
                active = conn.execute(f"SELECT COUNT(*) FROM workflow_runs WHERE workflow_id = ? AND status IN "
                                      f"({','.join('?' * len(ACTIVE_RUN))})", (workflow_id, *ACTIVE_RUN)).fetchone()[0]
                hour_ago = iso(self.clock() - timedelta(hours=1))
                recent = conn.execute("SELECT COUNT(*) FROM workflow_runs WHERE workflow_id = ? AND created_at > ?",
                                      (workflow_id, hour_ago)).fetchone()[0]
            if active:
                raise WorkflowError("already_running", "a run of this workflow is still active")
            if recent >= defn.max_runs_per_hour:
                self._audit("workflow_rate_limited", "blocked", workflow_id)
                raise WorkflowError("rate_limited", f"more than {defn.max_runs_per_hour} runs in the last hour")
        else:
            try:
                defn = WorkflowDef.model_validate(definition or {})
            except ValidationError as exc:
                raise WorkflowError("invalid_workflow", str(exc.errors()[0]["msg"])[:300]) from None
        run_id = "wfr_" + secrets.token_hex(6)
        now = iso(self.clock())
        full = defn.model_dump(mode="json")
        full["_payload"] = payload
        with self.db.transaction() as conn:
            conn.execute("INSERT INTO workflow_runs (id, workflow_id, name, status, trigger, definition_json,"
                         " budget_json, usage_json, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                         (run_id, workflow_id, defn.name, "queued", trigger[:60],
                          json.dumps(full, ensure_ascii=False, default=str)[:2_000_000],
                          json.dumps(defn.budget.model_dump()), json.dumps({"task_runs": 0}), now))
            for task in defn.tasks:
                conn.execute("INSERT INTO workflow_tasks (run_id, task_id, name, kind, spec_json, depends_json,"
                             " status) VALUES (?,?,?,?,?,?,?)",
                             (run_id, task.id, task.name or task.id, task.kind,
                              json.dumps(task.model_dump(mode="json"), ensure_ascii=False), json.dumps(task.after),
                              "pending"))
            if workflow_id is not None:
                conn.execute("UPDATE workflows SET last_run_at = ? WHERE id = ?", (now, workflow_id))
        self._log(run_id, None, "info", f"queued ({trigger})")
        self._audit("workflow_run", "queued", workflow_id or run_id, item_count=len(defn.tasks))
        return run_id

    def cancel_run(self, run_id: str, reason: str = "cancelled_by_owner") -> dict[str, Any]:
        stop = getattr(self.hub, "stop", None)
        with self._lock:
            for (rid, tid) in list(self._running):
                if rid == run_id and stop is not None:
                    stop.cancel_run(f"{rid}:{tid}", reason)
        with self.db.transaction() as conn:
            conn.execute("UPDATE workflow_tasks SET status='cancelled', error=?, finished_at=? WHERE run_id=? AND "
                         "status IN ('pending','waiting_approval','needs_attention','running')",
                         (reason, iso(self.clock()), run_id))
            conn.execute("UPDATE workflow_runs SET status='cancelled', error=?, finished_at=? WHERE id=? AND "
                         f"status IN ({','.join('?' * len(ACTIVE_RUN))})",
                         (reason, iso(self.clock()), run_id, *ACTIVE_RUN))
        self._log(run_id, None, "warning", f"cancelled: {reason}")
        return self.run(run_id)

    def emergency_stop(self) -> None:
        for run in self.runs(active_only=True, limit=500):
            self.cancel_run(run["id"], "emergency_stop")

    def decide(self, run_id: str, task_id: str, approve: bool) -> dict[str, Any]:
        task = self._task(run_id, task_id)
        if task["status"] != "waiting_approval":
            raise WorkflowError("not_waiting", "this task is not waiting for approval")
        spec = json.loads(task["spec_json"])
        if approve:
            spec["_approved"] = True
            status = "succeeded" if task["kind"] == "approval" else "pending"
            with self.db.transaction() as conn:
                conn.execute("UPDATE workflow_tasks SET status=?, spec_json=?, finished_at=? WHERE run_id=? AND "
                             "task_id=?", (status, json.dumps(spec), iso(self.clock()) if status == "succeeded"
                                           else None, run_id, task_id))
            self._log(run_id, task_id, "info", "approved by the owner")
        else:
            self._finish(run_id, task_id, "failed", error="rejected_by_owner")
            self._log(run_id, task_id, "warning", "rejected by the owner")
        self._refresh(run_id)
        return self.run(run_id)

    def resolve(self, run_id: str, task_id: str, action: str) -> dict[str, Any]:
        """For tasks that need attention (interrupted while they may have changed something)."""
        task = self._task(run_id, task_id)
        if task["status"] != "needs_attention":
            raise WorkflowError("not_waiting", "this task does not need attention")
        if action == "retry":
            with self.db.transaction() as conn:
                conn.execute("UPDATE workflow_tasks SET status='pending', error=NULL WHERE run_id=? AND task_id=?",
                             (run_id, task_id))
        elif action == "skip":
            self._finish(run_id, task_id, "skipped", error="skipped_by_owner")
        elif action == "cancel":
            return self.cancel_run(run_id)
        else:
            raise WorkflowError("invalid_action")
        self._log(run_id, task_id, "info", f"owner chose: {action}")
        self._refresh(run_id)
        return self.run(run_id)

    # ------------------------------------------------------------------ reading
    def _task(self, run_id: str, task_id: str) -> Any:
        with self.db.read() as conn:
            row = conn.execute("SELECT * FROM workflow_tasks WHERE run_id=? AND task_id=?", (run_id, task_id)
                               ).fetchone()
        if row is None:
            raise WorkflowError("not_found")
        return row

    def run(self, run_id: str, *, log_limit: int = 200) -> dict[str, Any]:
        with self.db.read() as conn:
            row = conn.execute("SELECT * FROM workflow_runs WHERE id = ?", (run_id,)).fetchone()
            if row is None:
                raise WorkflowError("not_found")
            tasks = conn.execute("SELECT * FROM workflow_tasks WHERE run_id = ? ORDER BY rowid", (run_id,)).fetchall()
            logs = conn.execute("SELECT task_id, at, level, message FROM workflow_log WHERE run_id = ? ORDER BY id "
                                "DESC LIMIT ?", (run_id, log_limit)).fetchall()
        done = sum(1 for t in tasks if t["status"] in DONE_TASK)
        out_tasks = []
        for t in tasks:
            result = json.loads(t["result_json"]) if t["result_json"] else None
            out_tasks.append({"id": t["task_id"], "name": t["name"], "kind": t["kind"], "status": t["status"],
                              "after": json.loads(t["depends_json"]), "attempts": t["attempts"], "error": t["error"],
                              "started_at": t["started_at"], "finished_at": t["finished_at"],
                              "approval": (result or {}).get("approval") if t["status"] == "waiting_approval"
                              else None,
                              "output": (result or {}).get("output") if t["status"] == "succeeded" else None})
        return {"id": row["id"], "workflow_id": row["workflow_id"], "name": row["name"], "status": row["status"],
                "trigger": row["trigger"], "error": row["error"], "created_at": row["created_at"],
                "started_at": row["started_at"], "finished_at": row["finished_at"],
                "budget": json.loads(row["budget_json"]), "usage": json.loads(row["usage_json"]),
                "progress": {"done": done, "total": len(tasks)}, "tasks": out_tasks,
                "log": [dict(r) for r in reversed(logs)]}

    def runs(self, *, workflow_id: str | None = None, active_only: bool = False, limit: int = 50) -> list[dict]:
        sql = "SELECT id FROM workflow_runs"
        where, args = [], []
        if workflow_id:
            where.append("workflow_id = ?")
            args.append(workflow_id)
        if active_only:
            where.append(f"status IN ({','.join('?' * len(ACTIVE_RUN))})")
            args.extend(ACTIVE_RUN)
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY created_at DESC, rowid DESC LIMIT ?"
        with self.db.read() as conn:
            ids = [r["id"] for r in conn.execute(sql, (*args, limit)).fetchall()]
        return [{k: v for k, v in self.run(i, log_limit=0).items() if k != "log"} for i in ids]

    # ================================================================== the loop
    def start_background(self, interval_s: float = 1.0) -> None:
        if self._thread is not None:
            return
        self.recover()

        def loop() -> None:
            while not self._stop.wait(interval_s):
                try:
                    self.tick()
                except Exception:  # noqa: BLE001 - the engine must keep running
                    log.exception("workflow tick failed")

        self._thread = threading.Thread(target=loop, daemon=True, name="jarvis-workflows")
        self._thread.start()

    def shutdown(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(5)
            self._thread = None
        self._pool.shutdown(wait=False, cancel_futures=True)

    def tick(self) -> None:
        self._fire_schedules()
        self._scan_folders()
        with self.db.read() as conn:
            active = [r["id"] for r in conn.execute(
                f"SELECT id FROM workflow_runs WHERE status IN ({','.join('?' * len(ACTIVE_RUN))}) ORDER BY "
                "created_at", ACTIVE_RUN).fetchall()]
        for run_id in active:
            self._advance(run_id)

    def recover(self) -> int:
        """After a restart: running tasks were interrupted. Safe ones run again; others wait for the owner."""
        recovered = 0
        with self.db.read() as conn:
            rows = conn.execute("SELECT t.run_id, t.task_id, t.kind, t.spec_json FROM workflow_tasks t JOIN "
                                "workflow_runs r ON r.id = t.run_id WHERE t.status = 'running'").fetchall()
        for row in rows:
            spec = json.loads(row["spec_json"])
            safe = row["kind"] in ("wait", "approval") or self._safe_to_repeat(row["kind"], spec)
            with self.db.transaction() as conn:
                conn.execute("UPDATE workflow_tasks SET status=?, error=? WHERE run_id=? AND task_id=?",
                             ("pending" if safe else "needs_attention", None if safe else "interrupted",
                              row["run_id"], row["task_id"]))
            self._log(row["run_id"], row["task_id"], "warning",
                      "interrupted by a restart: " + ("resumed" if safe else
                                                      "it may already have taken effect - waiting for the owner"))
            recovered += 1
        with self.db.read() as conn:
            run_ids = [r["id"] for r in conn.execute(
                f"SELECT id FROM workflow_runs WHERE status IN ({','.join('?' * len(ACTIVE_RUN))})",
                ACTIVE_RUN).fetchall()]
        for run_id in run_ids:
            self._refresh(run_id)
        return recovered

    def _safe_to_repeat(self, kind: str, spec: dict[str, Any]) -> bool:
        name, _ = self._tool_call(kind, spec)
        tool = self.registry.get(name) if name else None
        if tool is None:
            return False
        if not tool.mutating:
            return True
        return bool(tool.transactional)  # DB-only: the idempotency key makes a repeat return the stored result

    # ------------------------------------------------------------------ scheduling
    def _fire_schedules(self) -> None:
        now = self.clock()
        with self.db.read() as conn:
            due = conn.execute("SELECT id, trigger_json FROM workflows WHERE enabled = 1 AND next_run_at IS NOT NULL "
                               "AND next_run_at <= ?", (iso(now),)).fetchall()
        for row in due:
            trigger = Trigger.model_validate(json.loads(row["trigger_json"]))
            nxt = next_fire(trigger, now, self.tz)
            with self.db.transaction() as conn:
                conn.execute("UPDATE workflows SET next_run_at = ? WHERE id = ?", (iso(nxt) if nxt else None,
                                                                                  row["id"]))
            try:
                self.start(row["id"], trigger=f"schedule:{trigger.type}")
            except WorkflowError as exc:
                self._audit("workflow_trigger_skipped", exc.code, row["id"])

    def on_webhook(self, hook_id: str, hook_name: str, event_id: int) -> None:
        """Inbound webhook received (integrations manager listener)."""
        event = None
        integrations = getattr(self.hub, "integrations", None)
        if integrations is not None:
            event = integrations.event(event_id)
        for wf in self.workflows():
            if wf["enabled"] and wf["trigger"].get("type") == "webhook" and wf["trigger"].get("hook_id") == hook_id:
                payload = {"event_id": event_id, "hook": hook_name,
                           "body": (event or {}).get("body", "")[:100_000]}
                try:
                    self.start(wf["id"], trigger=f"webhook:{hook_name}"[:60], payload=payload)
                except WorkflowError as exc:
                    self._audit("workflow_trigger_skipped", exc.code, wf["id"])

    def _folder(self, virtual: str) -> Any:
        guard = getattr(self.hub, "guard", None)
        if guard is None:
            raise WorkflowError("invalid_workflow", "folders unavailable")
        from ..tool_errors import ToolError

        try:
            return guard.resolve(virtual, kind="dir")
        except ToolError as exc:
            raise WorkflowError("invalid_workflow", f"folder trigger: {exc.code}") from None

    def _scan_folders(self, *, force: bool = False) -> None:
        now = time.monotonic()
        if not force and now - self._last_folder_scan < 30:
            return
        self._last_folder_scan = now
        for wf in self.workflows():
            trig = wf["trigger"]
            if not wf["enabled"] or trig.get("type") != "folder":
                continue
            try:
                resolved = self._folder(trig["folder"])
                names = {p.name for p in sorted(resolved.path.iterdir())[:5000]
                         if p.is_file() and fnmatch.fnmatch(p.name.lower(), (trig.get("pattern") or "*").lower())}
            except (WorkflowError, OSError):
                continue
            seen = self._folder_seen.get(wf["id"])
            self._folder_seen[wf["id"]] = names
            if seen is None:
                continue  # first look: remember what is there, react to new files only
            new = sorted(names - seen)
            if new:
                virtual = [f"{resolved.virtual}/{n}" for n in new[:100]]
                try:
                    self.start(wf["id"], trigger="folder", payload={"files": virtual})
                except WorkflowError as exc:
                    self._audit("workflow_trigger_skipped", exc.code, wf["id"])

    # ------------------------------------------------------------------ advancing a run
    def _advance(self, run_id: str) -> None:
        with self.db.read() as conn:
            run = conn.execute("SELECT * FROM workflow_runs WHERE id = ?", (run_id,)).fetchone()
            tasks = conn.execute("SELECT * FROM workflow_tasks WHERE run_id = ? ORDER BY rowid", (run_id,)).fetchall()
        if run is None or run["status"] not in ACTIVE_RUN:
            return
        definition = json.loads(run["definition_json"])
        budget = json.loads(run["budget_json"])
        usage = json.loads(run["usage_json"])
        now = self.clock()
        if run["started_at"] is None:
            with self.db.transaction() as conn:
                conn.execute("UPDATE workflow_runs SET started_at=?, status='running' WHERE id=?", (iso(now), run_id))
            run_started = now
        else:
            run_started = _parse(run["started_at"]) or now
        # budgets: time, model tokens / cost (agent tasks), task executions
        elapsed = (now - run_started).total_seconds()
        tokens, cost = self._model_usage(run_id)
        usage.update(seconds=round(elapsed, 1), tokens=tokens, cost_usd=round(cost, 6))
        with self.db.transaction() as conn:
            conn.execute("UPDATE workflow_runs SET usage_json=? WHERE id=?", (json.dumps(usage), run_id))
        exceeded = None
        if elapsed > budget["max_seconds"]:
            exceeded = "time"
        elif budget["max_tokens"] and tokens > budget["max_tokens"]:
            exceeded = "tokens"
        elif cost > budget["max_cost_usd"] + 1e-9:
            exceeded = "cost"
        if exceeded:
            self._log(run_id, None, "error", f"budget exceeded: {exceeded}")
            self.cancel_run(run_id, f"budget_exceeded:{exceeded}")
            with self.db.transaction() as conn:
                conn.execute("UPDATE workflow_runs SET status='failed' WHERE id=?", (run_id,))
            return
        by_id = {t["task_id"]: t for t in tasks}
        for t in tasks:
            if t["status"] == "waiting_approval":
                started = _parse(t["started_at"]) or now
                if (now - started).total_seconds() > APPROVAL_TTL_S:
                    self._finish(run_id, t["task_id"], "failed", error="approval_expired")
            if t["status"] == "running" and t["kind"] == "wait":
                until = _parse((json.loads(t["result_json"] or "{}")).get("until"))
                if until is not None and now >= until:
                    self._finish(run_id, t["task_id"], "succeeded", output={"waited_until": iso(until)})
        with self.db.read() as conn:
            tasks = conn.execute("SELECT * FROM workflow_tasks WHERE run_id = ? ORDER BY rowid", (run_id,)).fetchall()
        by_id = {t["task_id"]: t for t in tasks}
        # dependencies that failed -> skip dependents; stop-on-failure cancels the rest
        failed = {t["task_id"] for t in tasks if t["status"] in ("failed", "cancelled")}
        if failed and definition.get("on_failure", "stop") == "stop":
            for t in tasks:
                if t["status"] == "pending":
                    self._finish(run_id, t["task_id"], "skipped", error="run_stopped_after_failure")
        else:
            changed = True
            while changed:
                changed = False
                for t in tasks:
                    status = by_id[t["task_id"]]["status"]
                    deps = json.loads(t["depends_json"])
                    if status == "pending" and any(by_id[d]["status"] in ("failed", "cancelled", "skipped")
                                                   for d in deps):
                        self._finish(run_id, t["task_id"], "skipped", error="dependency_not_done")
                        with self.db.read() as conn:
                            by_id[t["task_id"]] = conn.execute("SELECT * FROM workflow_tasks WHERE run_id=? AND "
                                                               "task_id=?", (run_id, t["task_id"])).fetchone()
                        changed = True
        with self.db.read() as conn:
            tasks = conn.execute("SELECT * FROM workflow_tasks WHERE run_id = ? ORDER BY rowid", (run_id,)).fetchall()
        by_id = {t["task_id"]: t for t in tasks}
        limit = max(1, min(int(definition.get("max_parallel", 2)), int(self.capacity())))
        running = sum(1 for t in tasks if t["status"] == "running" and t["kind"] != "wait")
        for t in tasks:
            if t["status"] != "pending":
                continue
            deps = json.loads(t["depends_json"])
            if not all(by_id[d]["status"] in ("succeeded",) for d in deps):
                continue
            spec = json.loads(t["spec_json"])
            nb = _parse(spec.get("_not_before"))
            if nb is not None and now < nb:
                continue
            if t["kind"] not in ("wait", "approval") and running >= limit:
                break
            if usage.get("task_runs", 0) >= budget["max_task_runs"]:
                self._log(run_id, None, "error", "budget exceeded: task executions")
                self.cancel_run(run_id, "budget_exceeded:task_runs")
                with self.db.transaction() as conn:
                    conn.execute("UPDATE workflow_runs SET status='failed' WHERE id=?", (run_id,))
                return
            usage["task_runs"] = usage.get("task_runs", 0) + 1
            with self.db.transaction() as conn:
                conn.execute("UPDATE workflow_runs SET usage_json=? WHERE id=?", (json.dumps(usage), run_id))
            if t["kind"] not in ("wait", "approval"):
                running += 1
            self._dispatch(run_id, t, definition)
        self._refresh(run_id)

    def _refresh(self, run_id: str) -> None:
        with self.db.read() as conn:
            run = conn.execute("SELECT status, definition_json FROM workflow_runs WHERE id=?", (run_id,)).fetchone()
            statuses = [r["status"] for r in conn.execute("SELECT status FROM workflow_tasks WHERE run_id=?",
                                                          (run_id,)).fetchall()]
        if run is None or run["status"] not in ACTIVE_RUN:
            return
        if all(s in DONE_TASK for s in statuses):
            status = "failed" if any(s in ("failed", "cancelled") for s in statuses) else "succeeded"
        elif "running" in statuses or "pending" in statuses and "waiting_approval" not in statuses \
                and "needs_attention" not in statuses:
            status = "running"
        elif "waiting_approval" in statuses:
            status = "waiting_approval"
        elif "needs_attention" in statuses:
            status = "needs_attention"
        else:
            status = "running"
        finished = iso(self.clock()) if status in ("succeeded", "failed") else None
        with self.db.transaction() as conn:
            conn.execute("UPDATE workflow_runs SET status=?, finished_at=COALESCE(?, finished_at) WHERE id=? AND "
                         f"status IN ({','.join('?' * len(ACTIVE_RUN))})", (status, finished, run_id, *ACTIVE_RUN))
        if finished:
            self._log(run_id, None, "info", f"finished: {status}")
            self._audit("workflow_run", status, run_id)

    # ------------------------------------------------------------------ one task
    def _dispatch(self, run_id: str, task: Any, definition: dict[str, Any]) -> None:
        kind, task_id = task["kind"], task["task_id"]
        spec = json.loads(task["spec_json"])
        now = self.clock()
        with self.db.transaction() as conn:
            conn.execute("UPDATE workflow_tasks SET status='running', started_at=?, attempts=attempts+1 WHERE "
                         "run_id=? AND task_id=?", (iso(now), run_id, task_id))
        if kind == "wait":
            until = now + timedelta(seconds=float(spec.get("seconds") or 0))
            with self.db.transaction() as conn:
                conn.execute("UPDATE workflow_tasks SET result_json=? WHERE run_id=? AND task_id=?",
                             (json.dumps({"until": iso(until)}), run_id, task_id))
            self._log(run_id, task_id, "info", f"waiting until {iso(until)}")
            return
        if kind == "approval":
            if spec.get("_approved"):
                self._finish(run_id, task_id, "succeeded", output={"approved": True})
                return
            message, _ = self._render(spec.get("message") or "Continue?", run_id, definition)
            self._wait_for_owner(run_id, task_id, {"summary": str(message)[:1000], "reason": "approval_step"})
            return
        self._log(run_id, task_id, "info", "started")
        if self.inline:
            self._execute(run_id, task_id, spec, kind, definition)
        else:
            future = self._pool.submit(self._execute, run_id, task_id, spec, kind, definition)
            with self._lock:
                self._running[(run_id, task_id)] = future
            future.add_done_callback(lambda _f: self._done(run_id, task_id))

    def _done(self, run_id: str, task_id: str) -> None:
        with self._lock:
            self._running.pop((run_id, task_id), None)
        try:
            self._refresh(run_id)
        except Exception:  # noqa: BLE001
            log.debug("refresh failed", exc_info=True)

    def _tool_call(self, kind: str, spec: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
        if kind == "tool":
            return spec.get("tool"), dict(spec.get("args") or {})
        if kind == "integration":
            manager = getattr(self.hub, "integrations", None)
            name = "integration_write"
            if manager is not None:
                try:
                    if manager.action(spec["service"], spec["action"]).kind == "read":
                        name = "integration_read"
                except Exception:  # noqa: BLE001 - unknown service/action: integration_write refuses it clearly
                    pass
            return name, {"service": spec["service"], "action": spec["action"], "params": spec.get("params") or {}}
        return None, {}

    def _execute(self, run_id: str, task_id: str, spec: dict[str, Any], kind: str, definition: dict) -> None:
        try:
            if kind == "agent":
                self._run_agent(run_id, task_id, spec, definition)
            else:
                self._run_tool(run_id, task_id, spec, kind, definition)
        except WorkflowError as exc:
            self._finish(run_id, task_id, "failed", error=f"{exc.code}: {exc.detail}"[:500])
        except Exception as exc:  # noqa: BLE001 - one task never takes down the engine
            log.exception("workflow task %s/%s crashed", run_id, task_id)
            self._finish(run_id, task_id, "failed", error=f"internal_error: {type(exc).__name__}")

    def _run_tool(self, run_id: str, task_id: str, spec: dict[str, Any], kind: str, definition: dict) -> None:
        from ..policy import Decision, TurnContext, evaluate
        from ..tool_errors import ToolError
        from ..tools.executor import execute_tool

        name, raw = self._tool_call(kind, spec)
        if not name or name in NO_WORKFLOW_TOOLS:
            raise WorkflowError("not_allowed", f"{name} cannot run inside a workflow")
        if name in self.hidden_tools():
            raise WorkflowError("tool_unavailable", f"{name} is switched off or blocked (e.g. Private mode)")
        tool = self.registry.get(name)
        if tool is None:
            raise WorkflowError("tool_unavailable", name)
        args_dict, tainted = self._render(raw, run_id, definition)
        hub = self.hub
        turn = TurnContext(
            direct_user_message=not tainted, untrusted_content_in_context=tainted,
            scope_modes=hub.scopes.modes() if getattr(hub, "scopes", None) is not None else None,
            automation_stopped=bool(getattr(hub, "stop", None) is not None and hub.stop.latched), services=hub,
            run_id=run_id,
            tool_modes=hub.tool_modes.modes() if getattr(hub, "tool_modes", None) is not None else None)
        decision = evaluate(name, args_dict, self.registry, turn)
        approved = bool(spec.get("_approved"))
        if decision.decision is Decision.DENY:
            raise WorkflowError("denied", decision.reason)
        if decision.decision is Decision.CONFIRM and not approved or (tainted and not approved):
            args = decision.args
            if args is None:
                raise WorkflowError("denied", decision.reason)
            summary = name
            preview: Any = args.model_dump(mode="json")
            ctx = self._ctx(run_id, task_id)
            try:
                if tool.summarize is not None:
                    summary = tool.summarize(ctx, args, "en")
                if tool.preview is not None:
                    preview = tool.preview(ctx, args, "en")
            except ToolError as exc:
                raise WorkflowError("denied", exc.code) from None
            self._wait_for_owner(run_id, task_id, {
                "summary": summary, "tool": name, "arguments": args.model_dump(mode="json"), "preview": preview,
                "reason": "uses data from an earlier step or a trigger" if tainted else decision.reason,
                "untrusted_input": tainted})
            return
        args = decision.args if decision.args is not None else tool.args_model.model_validate(args_dict)
        stop = getattr(hub, "stop", None)
        token = stop.token(f"{run_id}:{task_id}") if stop is not None else None
        try:
            result = execute_tool(self.db, tool, args, settings=self.settings, clock=self._iso_clock,
                                  session_id=None, idempotency_key=f"wf:{run_id}:{task_id}", services=hub,
                                  request_id=f"wf_{run_id}_{task_id}", run_id=None, cancel=token, approved=approved,
                                  preview=None)
        except ToolError as exc:
            retries = int(spec.get("retries") or 0)
            attempts = self._task(run_id, task_id)["attempts"]
            if (not tool.mutating and exc.code not in ("cancelled", "emergency_stop") and attempts <= retries):
                spec["_not_before"] = iso(self.clock() + timedelta(seconds=2 ** attempts))
                with self.db.transaction() as conn:
                    conn.execute("UPDATE workflow_tasks SET status='pending', spec_json=?, error=? WHERE run_id=? "
                                 "AND task_id=?", (json.dumps(spec), exc.code, run_id, task_id))
                self._log(run_id, task_id, "warning", f"{exc.code}: will retry")
                return
            detail = exc.detail if isinstance(exc.detail, dict) else {}
            outcome = " (outcome unknown - check before repeating)" if detail.get("outcome") == "unknown" else ""
            raise WorkflowError(exc.code, (str(detail.get("detail", "")) + outcome).strip()) from None
        finally:
            if stop is not None:
                stop.release(f"{run_id}:{task_id}")
        self._finish(run_id, task_id, "succeeded", output=result)

    def _run_agent(self, run_id: str, task_id: str, spec: dict[str, Any], definition: dict) -> None:
        if self.agent_runner is None:
            raise WorkflowError("unavailable", "no model available for agent tasks")
        prompt, tainted = self._render(spec.get("prompt") or "", run_id, definition)
        if tainted and not spec.get("_approved"):
            self._wait_for_owner(run_id, task_id, {
                "summary": "Agent task with data from an earlier step or a trigger", "prompt": str(prompt)[:4000],
                "reason": "uses data from an earlier step or a trigger", "untrusted_input": True})
            return
        stop = getattr(self.hub, "stop", None)
        token = stop.token(f"{run_id}:{task_id}") if stop is not None else None
        try:
            result = self.agent_runner(prompt=str(prompt), untrusted=tainted, request_id=f"wf_{run_id}_{task_id}",
                                       cancel=token, timeout_s=float(spec.get("timeout_s") or 300),
                                       title=f"Workflow: {definition.get('name', '')}"[:80])
        finally:
            if stop is not None:
                stop.release(f"{run_id}:{task_id}")
        status = result.get("state")
        if status in ("cancelled", "failed") or result.get("error_code"):
            raise WorkflowError(result.get("error_code") or status or "failed", str(result.get("reply", ""))[:300])
        self._finish(run_id, task_id, "succeeded", output={"reply": result.get("reply"),
                                                          "run_id": result.get("run_id")})

    # ------------------------------------------------------------------ helpers
    def _wait_for_owner(self, run_id: str, task_id: str, approval: dict[str, Any]) -> None:
        with self.db.transaction() as conn:
            conn.execute("UPDATE workflow_tasks SET status='waiting_approval', result_json=?, started_at=? WHERE "
                         "run_id=? AND task_id=?",
                         (json.dumps({"approval": approval}, ensure_ascii=False, default=str)[:RESULT_MAX],
                          iso(self.clock()), run_id, task_id))
        self._log(run_id, task_id, "info", "waiting for the owner's approval")

    def _finish(self, run_id: str, task_id: str, status: str, *, output: Any = None, error: str | None = None) -> None:
        body = json.dumps({"output": output}, ensure_ascii=False, default=str) if output is not None else None
        if body is not None and len(body) > RESULT_MAX:
            body = json.dumps({"output": {"truncated": True, "text": body[:RESULT_MAX - 200]}})
        with self.db.transaction() as conn:
            conn.execute("UPDATE workflow_tasks SET status=?, result_json=COALESCE(?, result_json), error=?, "
                         "finished_at=? WHERE run_id=? AND task_id=? AND status NOT IN ('cancelled')",
                         (status, body, error, iso(self.clock()), run_id, task_id))
        self._log(run_id, task_id, "info" if status == "succeeded" else "warning",
                  status + (f": {error}" if error else ""))

    def _render(self, value: Any, run_id: str, definition: dict[str, Any]) -> tuple[Any, bool]:
        """Fill {{tasks.<id>.output...}} / {{trigger...}}; any filled value makes the task 'tainted'."""
        tainted = False
        outputs: dict[str, Any] | None = None

        def lookup(ref: str) -> Any:
            nonlocal outputs, tainted
            tainted = True
            parts = ref.split(".")
            if parts[0] == "trigger":
                current: Any = {"payload": definition.get("_payload")}.get("payload") or {}
                parts = parts[1:]
            else:
                if outputs is None:
                    with self.db.read() as conn:
                        outputs = {r["task_id"]: (json.loads(r["result_json"] or "{}")).get("output") for r in
                                   conn.execute("SELECT task_id, result_json FROM workflow_tasks WHERE run_id=?",
                                                (run_id,)).fetchall()}
                current = outputs.get(parts[1])
                parts = parts[3:] if len(parts) > 2 and parts[2] == "output" else parts[2:]
            for part in parts:
                if isinstance(current, dict):
                    current = current.get(part)
                elif isinstance(current, list) and part.isdigit() and int(part) < len(current):
                    current = current[int(part)]
                else:
                    return None
            return current

        def fill(obj: Any) -> Any:
            if isinstance(obj, str):
                whole = TEMPLATE.fullmatch(obj.strip())
                if whole:
                    return lookup(whole.group(1))
                return TEMPLATE.sub(lambda m: (lambda v: v if isinstance(v, str) else json.dumps(
                    v, ensure_ascii=False, default=str))(lookup(m.group(1))), obj)
            if isinstance(obj, dict):
                return {k: fill(v) for k, v in obj.items()}
            if isinstance(obj, list):
                return [fill(v) for v in obj]
            return obj

        return fill(value), tainted

    def _model_usage(self, run_id: str) -> tuple[int, float]:
        try:
            with self.db.read() as conn:
                row = conn.execute("SELECT COALESCE(SUM(input_tokens + output_tokens), 0), "
                                   "COALESCE(SUM(billed_cost_usd), 0) FROM usage_events WHERE request_id LIKE ?",
                                   (f"wf_{run_id}_%",)).fetchone()
            return int(row[0] or 0), float(row[1] or 0.0)
        except Exception:  # noqa: BLE001
            return 0, 0.0

    def _ctx(self, run_id: str, task_id: str) -> Any:
        from ..tools.registry import ToolContext

        return ToolContext(conn=None, settings=self.settings, clock=self._iso_clock, services=self.hub,
                           request_id=f"wf_{run_id}_{task_id}", db=self.db)

    def _iso_clock(self) -> datetime:
        return self.clock()

    def _log(self, run_id: str, task_id: str | None, level: str, message: str) -> None:
        try:
            with self.db.transaction() as conn:
                conn.execute("INSERT INTO workflow_log (run_id, task_id, at, level, message) VALUES (?,?,?,?,?)",
                             (run_id, task_id, iso(self.clock()), level, message[:1000]))
        except Exception:  # noqa: BLE001
            log.debug("workflow log failed", exc_info=True)

    def _audit(self, event: str, status: str, ref: str, **kw: Any) -> None:
        if self.audit is not None:
            try:
                self.audit.record(event_type=event, status=status, tool=ref[:60], **kw)
            except Exception:  # noqa: BLE001
                pass
