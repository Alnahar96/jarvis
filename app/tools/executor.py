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
) -> dict[str, Any]:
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
                        return json.loads(row["result"])
                ctx = ToolContext(conn=conn, settings=settings, clock=clock, session_id=session_id,
                                  external_provider=external_provider)
                result = spec.handler(ctx, args)
                if key is not None:
                    conn.execute(
                        "INSERT INTO idempotency_keys (key, request_hash, result, created_at)"
                        " VALUES (?, ?, ?, ?)",
                        (key, fingerprint, canonical_json(result), iso(clock())),
                    )
                return result
        except (TransientToolError, sqlite3.OperationalError):
            if attempt + 1 < attempts:
                continue
            raise ToolError("transient_failure") from None
    raise ToolError("transient_failure")  # pragma: no cover - loop always returns or raises
