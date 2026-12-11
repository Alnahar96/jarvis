"""Runs a validated tool inside a transaction.

- Mutations run exactly once per idempotency key: the key is stored in the same transaction
  as the change, so a retried request returns the stored result instead of duplicating work.
- Safe reads are retried at most once on transient errors; mutations are never retried.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from ..config import Settings
from ..db import Database
from ..permissions.cancel import Cancelled
from ..util import Clock, canonical_json, iso, sha256_hex
from .registry import ToolArgs, ToolContext, ToolError, ToolSpec, TransientToolError


def args_fingerprint(spec: ToolSpec, args: ToolArgs) -> str:
    return sha256_hex(spec.name + "\n" + canonical_json(args.model_dump(mode="json")))


def execute_tool(
    db: Database,
    spec: ToolSpec,
    args: ToolArgs,
    *,
    settings: Settings,
    clock: Clock,
    session_id: str | None,
    idempotency_key: str | None = None,
    external_provider: bool = False,
    services: Any = None,
    request_id: str | None = None,
    run_id: str | None = None,
    cancel: Any = None,
    lang: str = "en",
    approved: bool = False,
    preview: Any = None,
    on_commit: Any = None,
) -> dict[str, Any]:
    """on_commit(conn, result): for transactional tools, runs inside the tool's transaction right before COMMIT
    (0.5: the operation's 'succeeded' record commits atomically with the change)."""
    extra = {"services": services, "request_id": request_id, "run_id": run_id, "cancel": cancel, "lang": lang,
             "db": db, "approved": approved, "preview": preview}
    if not spec.transactional:
        return _execute_direct(spec, args, settings=settings, clock=clock, session_id=session_id,
                               idempotency_key=idempotency_key, external_provider=external_provider, **extra)
    attempts = 1 if spec.mutating else 2
    fingerprint = args_fingerprint(spec, args)
    key = f"tool:{idempotency_key}" if (spec.mutating and idempotency_key) else None

    for attempt in range(attempts):
        try:
            with db.transaction(immediate=spec.mutating) as conn:
                if key is not None:
                    row = conn.execute(
                        "SELECT request_hash, result FROM idempotency_keys WHERE key = ?", (key,)
                    ).fetchone()
                    if row is not None:
                        if row["request_hash"] != fingerprint:
                            raise ToolError("idempotency_conflict")
                        replay = json.loads(row["result"])
                        if on_commit is not None:
                            on_commit(conn, replay)
                        return replay
                ctx = ToolContext(conn=conn, settings=settings, clock=clock, session_id=session_id,
                                  external_provider=external_provider, **extra)
                result = spec.handler(ctx, args)
                if key is not None:
                    conn.execute(
                        "INSERT INTO idempotency_keys (key, request_hash, result, created_at)"
                        " VALUES (?, ?, ?, ?)",
                        (key, fingerprint, canonical_json(result), iso(clock())),
                    )
                if on_commit is not None:
                    on_commit(conn, result)
                return result
        except (TransientToolError, sqlite3.OperationalError):
            if attempt + 1 < attempts:
                continue
            raise ToolError("transient_failure") from None
    raise ToolError("transient_failure")  # pragma: no cover - loop always returns or raises


def _execute_direct(spec: ToolSpec, args: ToolArgs, *, settings: Settings, clock: Clock,
                    session_id: str | None, idempotency_key: str | None, external_provider: bool,
                    **extra: Any) -> dict[str, Any]:
    """0.3 tools with external effects (files, desktop, browser, sandbox) run outside a DB transaction,
    usually in a worker thread, so a slow action never holds the database lock or blocks STOP."""
    db: Database = extra["db"]
    fingerprint = args_fingerprint(spec, args)
    key = f"tool:{idempotency_key}" if (spec.mutating and idempotency_key) else None
    if key is not None:
        with db.read() as conn:
            row = conn.execute("SELECT request_hash, result FROM idempotency_keys WHERE key = ?", (key,)).fetchone()
        if row is not None:
            if row["request_hash"] != fingerprint:
                raise ToolError("idempotency_conflict")
            return json.loads(row["result"])
    ctx = ToolContext(conn=None, settings=settings, clock=clock, session_id=session_id,
                      external_provider=external_provider, **extra)
    attempts = 1 if spec.mutating else 2
    for attempt in range(attempts):
        try:
            if ctx.cancel is not None:
                ctx.cancel.raise_if_cancelled()
            result = spec.handler(ctx, args)
            break
        except Cancelled as exc:
            raise ToolError("cancelled" if exc.reason != "emergency_stop" else "emergency_stop") from None
        except TransientToolError:
            if attempt + 1 < attempts:
                continue
            raise ToolError("transient_failure") from None
    if key is not None:
        with db.transaction() as conn:
            conn.execute("INSERT OR IGNORE INTO idempotency_keys (key, request_hash, result, created_at)"
                         " VALUES (?, ?, ?, ?)", (key, fingerprint, canonical_json(result), iso(clock())))
    return result
