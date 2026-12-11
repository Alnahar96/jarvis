"""Execution lifecycle (0.5): durable operations, gated side effects, tracked workers, hard cancellation.

Why this exists (audit findings AUDIT-002 and AUDIT-004):

- A Python thread cannot be killed. `asyncio.wait_for(asyncio.to_thread(...))` only stops *waiting*; the thread
  keeps running and could still change files after the task was reported as cancelled.
- After a crash, "please check before repeating" in the prompt is not a guarantee against duplicate effects.

What this module guarantees, and how:

1. Operations. Every tool call that runs gets a durable `op_id`. Its start is committed to `operations` *before*
   the tool runs; its end (succeeded / failed / cancelled) afterwards. A row that is still `started` after a restart
   was interrupted.
2. Side effects go through `perform()`. It refuses to start an effect once cancellation was requested for the
   worker (raises Cancelled, logs `blocked`), writes the *intent* (what will change, expected hashes) to
   `effect_log` before the effect, and marks it `done` after. Every file change, desktop input, browser action and
   download in JARVIS code goes through it (a test scans the code for direct writes).
3. Reconciliation. For an interrupted operation the intents are checked against the real state of the disk
   (file present with the expected SHA-256, source gone, ...): done / not_done / partial / unknown. Desktop and
   browser effects cannot be checked from outside -> unknown. Unknown or partial outcomes are never retried
   automatically: repeating such a call needs a fresh approval (orchestrator).
4. Workers. Tools run in tracked threads. Cancel has two phases: *requested* (token cancelled, effects revoked,
   child processes killed) and *confirmed* (the thread has really ended and its processes are reaped). A run is
   reported `cancelled` only when confirmed; until then it is `stopping`.
5. Hard cancellation. Work that can block inside third-party code (parsing untrusted documents) or that runs
   external programs is executed in a child process that is killed on cancel/timeout; termination is verified
   (`exitcode` set, process gone).

Fault injection (`JARVIS_FAULT_INJECTION`, tests only): crash the process at a named point to prove recovery.
"""

from __future__ import annotations

import asyncio
import contextvars
import hashlib
import json
import logging
import sys
import os
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .permissions.cancel import Cancelled, CancelToken
from .tool_errors import ToolError
from .util import iso

log = logging.getLogger("jarvis.execution")


# ---------------------------------------------------------------------- fault injection (tests only)
def fault(point: str, tool: str | None = None) -> None:
    """Crash (os._exit) or stall at a named point when JARVIS_FAULT_INJECTION names it. No-op otherwise.

    Format: "point[:tool][,point[:tool]...]"; points: after_intent, after_effect, after_effect_2 (second effect of
    an operation), before_success_record, sleep_after_effect (sleeps JARVIS_FAULT_SLEEP_S, default 60)."""
    spec = os.environ.get("JARVIS_FAULT_INJECTION")
    if not spec:
        return
    for item in spec.split(","):
        name, _, only = item.strip().partition(":")
        if name != point or (only and only != tool):
            continue
        if point.startswith("sleep_"):
            time.sleep(float(os.environ.get("JARVIS_FAULT_SLEEP_S", "60")))
            return
        log.warning("fault injection: exiting at %s (%s)", point, tool)
        os._exit(137)


# ---------------------------------------------------------------------- operation context
@dataclass
class OpContext:
    op_id: str | None
    tool: str
    run_id: str | None
    token: CancelToken | None
    journal: OperationJournal | None
    revoked: threading.Event = field(default_factory=threading.Event)
    effects: int = 0
    processes: list[Any] = field(default_factory=list)
    lock: threading.Lock = field(default_factory=threading.Lock)

    def cancelled(self) -> bool:
        return self.revoked.is_set() or (self.token is not None and self.token.cancelled)


_CURRENT: contextvars.ContextVar[OpContext | None] = contextvars.ContextVar("jarvis_op", default=None)


def current() -> OpContext | None:
    return _CURRENT.get()


@contextmanager
def bind(ctx: OpContext) -> Iterator[OpContext]:
    reset = _CURRENT.set(ctx)
    try:
        yield ctx
    finally:
        _CURRENT.reset(reset)


def check_cancelled() -> None:
    """For loops in our own code: raise if the current operation was cancelled."""
    ctx = _CURRENT.get()
    if ctx is not None and ctx.cancelled():
        raise Cancelled((ctx.token.reason if ctx.token is not None else None) or "cancelled")


def refuse_if_cancelled(kind: str, intent: dict[str, Any]) -> None:
    """Before preparing an effect (backups, temp files): refuse - and log the refusal - once cancelled."""
    ctx = _CURRENT.get()
    if ctx is not None and ctx.cancelled():
        if ctx.journal is not None:
            ctx.journal.effect(ctx.op_id, kind, intent, "blocked")
        raise Cancelled("effect_blocked_after_cancel")


def perform(kind: str, intent: dict[str, Any], fn: Callable[[], Any]) -> Any:
    """Run one side effect: refuse after cancellation, log the intent first, mark it done afterwards."""
    ctx = _CURRENT.get()
    journal = ctx.journal if ctx is not None else None
    if ctx is not None:
        with ctx.lock:
            if ctx.cancelled():
                if journal is not None:
                    journal.effect(ctx.op_id, kind, intent, "blocked")
                raise Cancelled("effect_blocked_after_cancel")
            ctx.effects += 1
            nth = ctx.effects
    else:
        nth = 1
    effect_id = journal.effect(ctx.op_id, kind, intent, "intent") if (journal is not None and ctx) else None
    tool = ctx.tool if ctx is not None else None
    fault("after_intent", tool)
    try:
        result = fn()
    except BaseException:
        if effect_id is not None:
            journal.effect_status(effect_id, "failed")  # type: ignore[union-attr]
        raise
    fault("after_effect", tool)
    if nth == 2:
        fault("after_effect_2", tool)
    fault("sleep_after_effect", tool)
    if effect_id is not None:
        journal.effect_status(effect_id, "done")  # type: ignore[union-attr]
    return result


def register_process(proc: Any) -> None:
    """A child process started by the current operation: killed when the operation is cancelled."""
    ctx = _CURRENT.get()
    if ctx is not None:
        with ctx.lock:
            ctx.processes.append(proc)
            cancelled = ctx.cancelled()
        if cancelled:
            _kill(proc)


def unregister_process(proc: Any) -> None:
    ctx = _CURRENT.get()
    if ctx is not None:
        with ctx.lock:
            if proc in ctx.processes:
                ctx.processes.remove(proc)


def _kill(proc: Any) -> None:
    try:
        killer = getattr(proc, "kill_tree", None) or getattr(proc, "kill", None)
        if killer is not None:
            killer()
    except Exception:  # noqa: BLE001 - a dead process cannot be killed again
        log.debug("kill failed", exc_info=True)


# ---------------------------------------------------------------------- journal
class OperationJournal:
    def __init__(self, db: Any, clock: Callable[[], Any]) -> None:
        self.db = db
        self.clock = clock

    def start(self, op_id: str, *, run_id: str | None, tool: str, signature: str | None, mutating: bool,
              approval_id: str | None = None, identity: Any = None) -> None:
        """identity: opident.CallIdentity - what the call changes, so an uncertain outcome can later be bound to
        the affected resources rather than to one exact argument spelling (0.5.1)."""
        ident_key = getattr(identity, "key", None)
        resources = json.dumps({"writes": list(identity.writes), "targets": list(identity.targets)},
                               ensure_ascii=False) if identity is not None else None
        with self.db.transaction() as conn:
            conn.execute("INSERT OR IGNORE INTO operations (op_id, run_id, approval_id, tool, signature, mutating,"
                         " status, started_at, identity, resources_json) VALUES (?, ?, ?, ?, ?, ?, 'started', ?, ?, ?)",
                         (op_id, run_id, approval_id, tool, signature, int(mutating), iso(self.clock()), ident_key,
                          resources))

    # ------------------------------------------------------------------ uncertain effects (0.5.1)
    def writes_of(self, row: dict[str, Any], channel: Callable[[str], str | None],
                  identify_args: Callable[[str, str], Any] | None = None) -> list[str]:
        """Every resource an operation may have changed: what its arguments named, what the effect log shows it
        really touched, and its channel (desktop / browser). Rows written by 0.5.0 have no stored resources: an
        approved one is identified from its approval's arguments; otherwise the effect log is what is known."""
        from .opident import effect_keys

        out: list[str] = []
        if row.get("resources_json"):
            try:
                out += list(json.loads(row["resources_json"]).get("writes") or [])
            except (TypeError, ValueError, AttributeError):
                pass
        elif row.get("approval_id") and identify_args is not None:
            with self.db.read() as conn:
                approval = conn.execute("SELECT args_json FROM pending_actions WHERE id = ?",
                                        (row["approval_id"],)).fetchone()
            if approval is not None:
                out += list(getattr(identify_args(row["tool"], approval["args_json"]), "writes", ()) or ())
        for e in self.effects(row["op_id"]):
            try:
                out += effect_keys(e["kind"], json.loads(e["intent_json"]))
            except (TypeError, ValueError):
                continue
        chan = channel(row["tool"])
        if chan:
            out.append(chan)
        return sorted(set(out))

    def open_uncertain(self) -> list[dict[str, Any]]:
        """Operations whose effect may or may not have happened and that nothing has settled yet (any run)."""
        with self.db.read() as conn:
            rows = conn.execute("SELECT * FROM operations WHERE outcome IN ('partial', 'unknown') AND mutating = 1"
                                " AND resolved_by IS NULL AND status != 'started' ORDER BY rowid").fetchall()
        return [dict(r) for r in rows]

    def rereconcile(self, row: dict[str, Any], transactional: bool, running: set[str] | None = None) -> bool:
        """Explicit reconciliation: look at the real state again. True when it is now known (done / not done);
        the operation is then settled as 'reconciled'. Desktop and browser effects stay unknown. Never while the
        operation's worker is still running (an unconfirmed stop): "nothing happened yet" is not "not done"."""
        if running and row["op_id"] in running:
            return False
        outcome, detail = self.reconcile(row, transactional)
        if outcome not in ("done", "not_done"):
            return False
        with self.db.transaction() as conn:
            conn.execute("UPDATE operations SET outcome = ?, reconciliation_json = ?, resolved_by = 'reconciled'"
                         " WHERE op_id = ? AND resolved_by IS NULL",
                         (outcome, json.dumps({**detail, "rereconciled_at": iso(self.clock())}, ensure_ascii=False),
                          row["op_id"]))
        return True

    def settle(self, op_ids: list[str], by: str) -> None:
        """The owner approved and JARVIS completed an operation on the same resources (fresh authorization)."""
        if not op_ids:
            return
        with self.db.transaction() as conn:
            conn.executemany("UPDATE operations SET resolved_by = ? WHERE op_id = ? AND resolved_by IS NULL",
                             [(by, op) for op in op_ids])

    def finish(self, op_id: str, status: str, *, result: Any = None, error_code: str | None = None,
               conn: Any = None) -> None:
        outcome = {"succeeded": "done", "failed": None, "cancelled": None}.get(status)
        if status != "succeeded" and isinstance(result, dict) and result.get("outcome") in ("partial", "unknown"):
            outcome = result["outcome"]  # stopped mid-way or not confirmed: the effect is uncertain
        body = None
        if result is not None:
            body = json.dumps(result, ensure_ascii=False, default=str)
            if len(body) > 200_000:
                body = json.dumps({"truncated": True})
        sql = ("UPDATE operations SET status = ?, outcome = COALESCE(?, outcome), result_json = ?, error_code = ?,"
               " finished_at = ? WHERE op_id = ? AND status = 'started'")
        params = (status, outcome, body, error_code, iso(self.clock()), op_id)
        if conn is not None:
            conn.execute(sql, params)
        else:
            with self.db.transaction() as c:
                c.execute(sql, params)

    def get(self, op_id: str) -> dict[str, Any] | None:
        with self.db.read() as conn:
            row = conn.execute("SELECT * FROM operations WHERE op_id = ?", (op_id,)).fetchone()
        return dict(row) if row else None

    def effect(self, op_id: str | None, kind: str, intent: dict[str, Any], status: str) -> int:
        with self.db.transaction() as conn:
            cur = conn.execute("INSERT INTO effect_log (op_id, kind, intent_json, status, created_at) VALUES"
                               " (?, ?, ?, ?, ?)", (op_id, kind, json.dumps(intent, ensure_ascii=False, default=str),
                                                    status, iso(self.clock())))
            return int(cur.lastrowid)

    def effect_status(self, effect_id: int, status: str) -> None:
        with self.db.transaction() as conn:
            conn.execute("UPDATE effect_log SET status = ?, finished_at = ? WHERE id = ?",
                         (status, iso(self.clock()), effect_id))

    def effects(self, op_id: str) -> list[dict[str, Any]]:
        with self.db.read() as conn:
            rows = conn.execute("SELECT * FROM effect_log WHERE op_id = ? ORDER BY id", (op_id,)).fetchall()
        return [dict(r) for r in rows]

    # ------------------------------------------------------------------ crash recovery
    def recover(self, transactional: Callable[[str], bool]) -> list[dict[str, Any]]:
        """At startup: every operation still 'started' was interrupted by a crash. Reconcile each against the real
        state; nothing is executed again."""
        with self.db.read() as conn:
            rows = [dict(r) for r in conn.execute("SELECT * FROM operations WHERE status = 'started'").fetchall()]
        results = []
        for row in rows:
            outcome, detail = self.reconcile(row, transactional(row["tool"]))
            with self.db.transaction() as conn:
                conn.execute("UPDATE operations SET status = 'interrupted', outcome = ?, reconciliation_json = ?,"
                             " finished_at = ? WHERE op_id = ? AND status = 'started'",
                             (outcome, json.dumps(detail, ensure_ascii=False), iso(self.clock()), row["op_id"]))
            results.append({"op_id": row["op_id"], "tool": row["tool"], "run_id": row["run_id"],
                            "approval_id": row["approval_id"], "outcome": outcome})
        return results

    def reconcile(self, row: dict[str, Any], transactional: bool) -> tuple[str, dict[str, Any]]:
        if transactional:
            # The tool's changes and its 'succeeded' record commit in one transaction: no record = rolled back.
            return "not_done", {"reason": "database transaction was not committed"}
        effects = self.effects(row["op_id"])
        checks = []
        for e in effects:
            if e["status"] in ("done", "reconciled_done"):
                state = "done"
            elif e["status"] in ("failed", "blocked", "reconciled_not_done"):
                state = "not_done"
            else:  # intent written, end unknown: look at the real state
                state = check_effect(e["kind"], json.loads(e["intent_json"]))
                new = {"done": "reconciled_done", "not_done": "reconciled_not_done"}.get(state, "unknown")
                self.effect_status(e["id"], new)
            checks.append({"kind": e["kind"], "state": state, "target": _public_target(e)})
        if not effects:
            return "not_done", {"reason": "no side effect had started", "effects": []}
        states = {c["state"] for c in checks}
        if "unknown" in states:
            outcome = "unknown"
        elif states == {"done"}:
            # every logged effect happened, but the operation may have had more effects planned that never started
            outcome = "partial" if not row.get("mutating") else "partial_or_done"
        elif states == {"not_done"}:
            outcome = "not_done"
        else:
            outcome = "partial"
        if outcome == "partial_or_done":
            outcome = "partial"  # we cannot know whether further effects were planned: never claim done
            if len(checks) == 1 and row["tool"] in SINGLE_EFFECT_TOOLS:
                outcome = "done"
        return outcome, {"effects": checks}


# Tools that perform exactly one side effect: "the one effect happened" means "the operation happened".
SINGLE_EFFECT_TOOLS = frozenset({
    "write_text_file", "generate_document", "create_report", "create_research_report", "create_project_report",
    "copy_file", "move_file", "rename_file", "create_folder", "apply_code_change", "download_file", "create_zip",
})


def _public_target(effect: dict[str, Any]) -> str | None:
    try:
        intent = json.loads(effect["intent_json"])
    except (TypeError, ValueError):
        return None
    return intent.get("virtual") or intent.get("action")


def _sha(path: str) -> str | None:
    try:
        digest = hashlib.sha256()
        with open(path, "rb") as fh:
            for block in iter(lambda: fh.read(1 << 20), b""):
                digest.update(block)
        return digest.hexdigest()
    except OSError:
        return None


def check_effect(kind: str, intent: dict[str, Any]) -> str:
    """done / not_done / unknown for one logged effect, from the real state of the machine."""
    try:
        if kind in ("file_write", "file_copy", "download"):
            target = intent["path"]
            tmp = intent.get("tmp")
            if tmp and os.path.lexists(tmp):
                try:
                    os.remove(tmp)  # a half-written temporary file is never the result
                except OSError:
                    pass
            if not os.path.lexists(target):
                return "not_done" if intent.get("previous_sha256") is None else "unknown"
            if intent.get("sha256") is None:  # download: size/content not known in advance; written atomically
                return "done" if intent.get("atomic") else "unknown"
            current = _sha(target)
            if current == intent["sha256"]:
                return "done"
            if current is not None and current == intent.get("previous_sha256"):
                return "not_done"
            return "unknown"
        if kind == "file_move":
            src, dst = intent["src"], intent["dst"]
            src_there, dst_there = os.path.lexists(src), os.path.lexists(dst)
            expected = intent.get("sha256")
            if not src_there and dst_there and (expected is None or _sha(dst) == expected):
                return "done"
            if src_there and (not dst_there or (intent.get("previous_sha256") and _sha(dst) == intent["previous_sha256"])):
                return "not_done"
            return "unknown"
        if kind == "file_mkdir":
            return "done" if os.path.isdir(intent["path"]) else "not_done"
        if kind == "file_trash":
            return "not_done" if os.path.lexists(intent["path"]) else "done"
        if kind == "ephemeral":
            return "not_done"  # nothing outside a temporary copy was changed
    except (KeyError, TypeError):
        return "unknown"
    return "unknown"  # desktop input, browser actions, external requests: cannot be verified from outside


def file_intent(kind: str, *, path: Path | None = None, src: Path | None = None, dst: Path | None = None,
                virtual: str | None = None, content_sha256: str | None = None, tmp: Path | None = None,
                atomic: bool = True) -> dict[str, Any]:
    """Intent record for a file effect: real paths (local DB only), expected and previous hashes."""
    intent: dict[str, Any] = {"virtual": virtual}
    if kind == "file_move":
        intent.update(src=str(src), dst=str(dst), sha256=_sha(str(src)) if src and src.is_file() else None,
                      previous_sha256=_sha(str(dst)) if dst and dst.is_file() else None)
    else:
        target = path or dst
        intent.update(path=str(target), sha256=content_sha256,
                      previous_sha256=_sha(str(target)) if target and target.is_file() else None,
                      tmp=str(tmp) if tmp else None, atomic=atomic)
    return intent


def write_new_file(path: Path, virtual: str | None, data: bytes, *, kind: str = "file_write") -> str:
    """Create a new file atomically through the effect gate: exclusive temp file next to the target, then one
    os.replace. Returns the SHA-256 of the content. Raises ToolError('target_exists') if the target appeared."""
    digest = hashlib.sha256(data).hexdigest()
    tmp = path.with_name(f".{path.name}.jarvis-tmp-{uuid.uuid4().hex[:6]}")
    check_cancelled()
    try:
        with open(tmp, "xb") as fh:  # effect-ok: temporary name; exclusive create never follows a planted link
            fh.write(data)

        def commit() -> None:
            if os.path.lexists(path):
                raise ToolError("target_exists")
            os.replace(tmp, path)

        perform(kind, file_intent("file_write", path=path, virtual=virtual, content_sha256=digest, tmp=tmp), commit)
    finally:
        if os.path.lexists(tmp):
            try:
                os.remove(tmp)  # effect-ok: our own temporary file
            except OSError:
                pass
    return digest


def commit_temp_file(tmp: Path, path: Path, virtual: str | None, *, kind: str = "file_write") -> str:
    """Move a finished temporary file (written by our code next to the target) to its final name through the
    effect gate. Returns its SHA-256."""
    digest = _sha(str(tmp))
    perform(kind, file_intent("file_write", path=path, virtual=virtual, content_sha256=digest, tmp=tmp),
            lambda: os.replace(tmp, path))
    return digest or ""


# ---------------------------------------------------------------------- workers (threads)
@dataclass
class Worker:
    id: str
    run_id: str | None
    tool: str
    ctx: OpContext
    started: float
    thread: threading.Thread | None = None
    done: threading.Event = field(default_factory=threading.Event)
    result: Any = None
    error: BaseException | None = None
    cancel_requested: float | None = None
    cancel_reason: str | None = None
    ended: float | None = None

    def public(self) -> dict[str, Any]:
        return {"id": self.id, "run_id": self.run_id, "tool": self.tool,
                "running_s": round(time.monotonic() - self.started, 1),
                "cancel_requested": self.cancel_requested is not None, "reason": self.cancel_reason,
                "processes": len(self.ctx.processes)}


class WorkerRegistry:
    """All tool executions in progress. The only place that can say 'this operation has really ended'."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._workers: dict[str, Worker] = {}
        self._drivers: dict[str, int] = {}  # run_id -> active request segments driving it
        self.on_idle: Callable[[str], None] | None = None  # called when a run has no worker/driver left

    # ------------------------------------------------------------------ start
    def start(self, fn: Callable[[], Any], *, ctx: OpContext) -> Worker:
        worker = Worker(id="w_" + uuid.uuid4().hex[:10], run_id=ctx.run_id, tool=ctx.tool, ctx=ctx,
                        started=time.monotonic())
        context = contextvars.copy_context()

        def target() -> None:
            try:
                with bind(ctx):
                    worker.result = fn()
            except BaseException as exc:  # noqa: BLE001 - handed to the waiting coroutine
                worker.error = exc
            finally:
                self._finished(worker)

        worker.thread = threading.Thread(target=context.run, args=(target,), daemon=True,
                                         name=f"jarvis-tool-{ctx.tool}")
        with self._lock:
            self._workers[worker.id] = worker
        worker.thread.start()
        return worker

    @contextmanager
    def inline(self, ctx: OpContext) -> Iterator[Worker]:
        """Track work that runs in the calling thread (approved actions run in the request's worker thread)."""
        worker = Worker(id="w_" + uuid.uuid4().hex[:10], run_id=ctx.run_id, tool=ctx.tool, ctx=ctx,
                        started=time.monotonic(), thread=threading.current_thread())
        with self._lock:
            self._workers[worker.id] = worker
        try:
            with bind(ctx):
                yield worker
        finally:
            self._finished(worker)

    def _finished(self, worker: Worker) -> None:
        worker.ended = time.monotonic()
        with self._lock:
            self._workers.pop(worker.id, None)
            procs = list(worker.ctx.processes)
        for proc in procs:  # a finished operation never leaves child processes behind
            if _alive(proc):
                _kill(proc)
        worker.done.set()
        if worker.run_id:
            self._maybe_idle(worker.run_id)

    # ------------------------------------------------------------------ drivers (request segments)
    @contextmanager
    def driving(self, run_id: str | None) -> Iterator[None]:
        if run_id:
            with self._lock:
                self._drivers[run_id] = self._drivers.get(run_id, 0) + 1
        try:
            yield
        finally:
            if run_id:
                with self._lock:
                    left = self._drivers.get(run_id, 1) - 1
                    if left <= 0:
                        self._drivers.pop(run_id, None)
                    else:
                        self._drivers[run_id] = left
                self._maybe_idle(run_id)

    def _maybe_idle(self, run_id: str) -> None:
        if self.on_idle is not None and self.idle(run_id):
            try:
                self.on_idle(run_id)
            except Exception:  # noqa: BLE001
                log.exception("idle callback failed")

    def idle(self, run_id: str) -> bool:
        with self._lock:
            return run_id not in self._drivers and not any(w.run_id == run_id for w in self._workers.values())

    # ------------------------------------------------------------------ cancel
    def request_cancel(self, worker: Worker, reason: str) -> None:
        with worker.ctx.lock:
            worker.ctx.revoked.set()
            if worker.cancel_requested is None:
                worker.cancel_requested = time.monotonic()
                worker.cancel_reason = reason
            procs = list(worker.ctx.processes)
        if worker.ctx.token is not None:
            worker.ctx.token.cancel(reason)
        for proc in procs:  # hard cancellation: child processes die now
            _kill(proc)

    def request_cancel_run(self, run_id: str | None, reason: str) -> list[Worker]:
        targets = [w for w in self.alive() if run_id is None or w.run_id == run_id]
        for worker in targets:
            self.request_cancel(worker, reason)
        return targets

    def alive(self) -> list[Worker]:
        with self._lock:
            return list(self._workers.values())

    def running_ops(self) -> set[str]:
        """Operation ids whose worker has not ended yet (an unconfirmed stop keeps its operation here)."""
        return {w.ctx.op_id for w in self.alive() if not w.done.is_set() and w.ctx.op_id}

    def for_run(self, run_id: str) -> list[Worker]:
        return [w for w in self.alive() if w.run_id == run_id]

    def wait_ended(self, workers: list[Worker], grace_s: float) -> list[Worker]:
        """Block up to grace_s; returns the workers that are still running (cancellation not confirmed)."""
        deadline = time.monotonic() + grace_s
        for worker in workers:
            worker.done.wait(max(0.0, deadline - time.monotonic()))
        return [w for w in workers if not w.done.is_set()]

    async def wait_ended_async(self, workers: list[Worker], grace_s: float) -> list[Worker]:
        deadline = time.monotonic() + grace_s
        while time.monotonic() < deadline and any(not w.done.is_set() for w in workers):
            await asyncio.sleep(0.02)
        return [w for w in workers if not w.done.is_set()]

    async def run_async(self, fn: Callable[[], Any], *, ctx: OpContext, timeout_s: float,
                        outer: CancelToken | None, grace_s: float) -> Any:
        """Start fn in a tracked worker and wait for it. On timeout or cancellation: request cancel, wait up to
        grace_s for the worker to really end, then raise ToolError (tool_timeout / cancelled). The error carries
        `confirmed` so the caller can tell 'stopped' from 'stop requested, still running'."""
        worker = self.start(fn, ctx=ctx)
        deadline = time.monotonic() + timeout_s
        reason = None
        while not worker.done.is_set():
            if time.monotonic() >= deadline:
                reason = "tool_timeout"
                break
            if outer is not None and outer.cancelled:
                reason = outer.reason or "cancelled"
                break
            await asyncio.sleep(0.02)
        if reason is not None:
            self.request_cancel(worker, reason)
            still = await self.wait_ended_async([worker], grace_s)
            code = "tool_timeout" if reason == "tool_timeout" else ("emergency_stop" if reason == "emergency_stop"
                                                                    else "cancelled")
            raise ToolError(code, confirmed=not still, worker=worker.id)
        if worker.error is not None:
            raise worker.error
        return worker.result


def _alive(proc: Any) -> bool:
    try:
        if hasattr(proc, "poll"):
            return proc.poll() is None
        if hasattr(proc, "is_alive"):
            return bool(proc.is_alive())
    except Exception:  # noqa: BLE001
        return False
    return False


# ---------------------------------------------------------------------- hard cancellation: child processes
class ProcessRunner:
    """Runs `module:function` calls in a reusable child process (`python -m app.isolated_worker`). Cancellation
    or a timeout kills the process; the kill is verified (process reaped, exit code known) before the call
    returns. Arguments and results travel as JSON lines (no pickle: a compromised child cannot run code in
    JARVIS). The worker exits by itself after idle_s seconds without work."""

    def __init__(self, *, memory_mb: int | None = None, idle_s: float | None = None) -> None:
        self.memory_mb = memory_mb
        self.idle_s = idle_s
        self._lock = threading.Lock()
        self._proc: Any = None
        self._replies: Any = None
        self.kills = 0
        self.starts = 0

    def _ensure(self) -> None:
        import queue
        import subprocess

        if self._proc is not None and self._proc.poll() is None:
            return
        if self._proc is not None:  # exited on its own (idle timeout or crash): reap it first
            self._reap(kill=False)
        project = str(Path(__file__).resolve().parent.parent)
        env = {k: v for k, v in os.environ.items() if not k.startswith("JARVIS_") and "KEY" not in k.upper()
               and "TOKEN" not in k.upper() and "SECRET" not in k.upper()}
        env["PYTHONPATH"] = project + os.pathsep + env.get("PYTHONPATH", "")
        env["PYTHONIOENCODING"] = "utf-8"
        kwargs: dict[str, Any] = {}
        if os.name == "posix":
            kwargs["preexec_fn"] = _child_dies_with_parent
        else:  # pragma: no cover - Windows
            kwargs["creationflags"] = 0x08000000  # CREATE_NO_WINDOW
        self._proc = subprocess.Popen(  # noqa: S603 - fixed module, no shell
            [sys.executable, "-m", "app.isolated_worker", str(self.memory_mb or 0), str(self.idle_s or 0)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, cwd=project, env=env,
            text=True, encoding="utf-8", bufsize=1, **kwargs)
        self._replies = queue.Queue()
        proc, replies = self._proc, self._replies

        def read() -> None:
            try:
                for line in proc.stdout:
                    replies.put(line)
            except (OSError, ValueError):
                pass
            replies.put(None)  # EOF: the worker ended

        threading.Thread(target=read, daemon=True, name="jarvis-isolated-reader").start()
        self.starts += 1

    @property
    def pid(self) -> int | None:
        return self._proc.pid if self._proc is not None else None

    def kill_tree(self) -> None:
        proc = self._proc
        if proc is not None and proc.poll() is None:
            kill_process_tree(proc)

    def poll(self) -> int | None:
        return self._proc.poll() if self._proc is not None else 0

    def _reap(self, *, kill: bool = True) -> bool:
        proc = self._proc
        if proc is None:
            return True
        if kill and proc.poll() is None:
            kill_process_tree(proc)
            self.kills += 1
        try:
            proc.wait(5)
        except Exception:  # noqa: BLE001 - subprocess.TimeoutExpired
            pass
        for stream in (proc.stdin, proc.stdout):
            try:
                if stream is not None:
                    stream.close()
            except OSError:
                pass
        gone = proc.poll() is not None
        self._proc, self._replies = None, None
        return gone

    def call(self, target: str, *args: Any, timeout_s: float, token: CancelToken | None = None,
             **kwargs: Any) -> Any:
        import queue

        with self._lock:  # one call at a time per runner
            self._ensure()
            register_process(self)
            try:
                try:
                    self._proc.stdin.write(json.dumps({"target": target, "args": list(args), "kwargs": kwargs},
                                                      ensure_ascii=False, default=str) + "\n")
                    self._proc.stdin.flush()
                except (OSError, ValueError):
                    self._reap()
                    raise ToolError("worker_crashed") from None
                deadline = time.monotonic() + timeout_s
                while True:
                    ctx = _CURRENT.get()
                    cancelled = (token is not None and token.cancelled) or (ctx is not None and ctx.cancelled())
                    if cancelled or time.monotonic() >= deadline:
                        verified = self._reap(kill=True)
                        raise ToolError("cancelled" if cancelled else "tool_timeout", confirmed=verified,
                                        hard_kill=True)
                    try:
                        line = self._replies.get(timeout=0.05)
                    except queue.Empty:
                        continue
                    if line is None:
                        self._reap(kill=False)
                        raise ToolError("worker_crashed")
                    try:
                        reply = json.loads(line)
                    except ValueError:
                        self._reap()
                        raise ToolError("worker_crashed") from None
                    if "ok" in reply:
                        return reply["ok"]
                    kind, text = (list(reply.get("error") or ["Error", ""]) + ["", ""])[:2]
                    if kind == "ToolError":
                        raise ToolError(text)
                    if kind == "ExtractionError":
                        raise ToolError("extraction_error", reason=text)
                    if kind == "MemoryError":  # incl. libraries that could not be mapped under the cap (0.5.1)
                        self._reap()
                        raise ToolError("worker_memory_limit", cause=text[:200])
                    raise ToolError("worker_error", detail=f"{kind}: {text}"[:200])
            finally:
                unregister_process(self)

    def close(self) -> None:
        with self._lock:
            if self._proc is not None:
                try:
                    self._proc.stdin.close()
                except OSError:
                    pass
                try:
                    self._proc.wait(2)
                except Exception:  # noqa: BLE001
                    pass
                self._reap(kill=True)


def kill_process_tree(proc: Any) -> None:
    """Kill a child process and everything it started. On Windows a venv's python.exe is a launcher that runs the
    real interpreter as ITS child, so killing only the launcher would leave the work running: taskkill /T."""
    if sys.platform == "win32":  # pragma: no cover - Windows
        import subprocess

        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True, timeout=15,  # noqa: S603,S607
                       check=False)
        if proc.poll() is None:
            proc.kill()
    else:
        proc.kill()


def _child_dies_with_parent() -> None:  # pragma: no cover - runs in the child before exec
    if sys.platform.startswith("linux"):
        try:
            import ctypes
            import signal

            ctypes.CDLL(None).prctl(1, signal.SIGKILL)  # PR_SET_PDEATHSIG
        except (OSError, AttributeError):
            pass


_SHARED: dict[int, ProcessRunner] = {}
_SHARED_LOCK = threading.Lock()


def shared_runner(memory_mb: int, idle_s: float | None = None) -> ProcessRunner:
    """One isolated worker process per JARVIS process (and memory limit), started on first use; it exits after
    idle_s seconds without work (light mode) and is started again when needed."""
    with _SHARED_LOCK:
        runner = _SHARED.get(memory_mb)
        if runner is None:
            runner = _SHARED[memory_mb] = ProcessRunner(memory_mb=memory_mb, idle_s=idle_s)
        return runner
