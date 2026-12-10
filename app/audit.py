"""Redacted audit events and log redaction.

Audit rows hold metadata only (event type, tool name, status, provider, error code) -
never note text, message content, tool arguments or secrets.
"""

from __future__ import annotations

import logging
import re
import threading
from collections.abc import Iterable
from typing import Any

from .db import Database
from .util import Clock, iso

_SAFE_NAME = re.compile(r"^[A-Za-z0-9_.\-]{1,64}$")

_SECRET_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\bsk-[A-Za-z0-9_\-]{8,}"), "[REDACTED]"),
    (re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9._\-~+/=]{8,}"), r"\1 [REDACTED]"),
    (
        re.compile(
            r"(?i)\b(api[_-]?key|access[_-]?token|secret|password|authorization|"
            r"x-csrf-token|jarvis_session)\b(\s*[:=]\s*)([^\s,;\"']+)"
        ),
        r"\1\2[REDACTED]",
    ),
]

_registered_secrets: set[str] = set()
_secrets_lock = threading.Lock()


def register_secret(value: str | None) -> None:
    """Register a runtime secret (session token, API key...) so logs never contain it."""
    if value and len(value) >= 8:
        with _secrets_lock:
            _registered_secrets.add(value)


def redact(text: str, extra_secrets: Iterable[str] = ()) -> str:
    with _secrets_lock:
        known = list(_registered_secrets)
    for secret in [*known, *extra_secrets]:
        if secret and len(secret) >= 8 and secret in text:
            text = text.replace(secret, "[REDACTED]")
    for pattern, replacement in _SECRET_PATTERNS:
        text = pattern.sub(replacement, text)
    return text


def safe_name(value: str | None) -> str | None:
    """Tool names / error codes may originate from a model; keep only safe identifiers."""
    if value is None:
        return None
    return value if _SAFE_NAME.fullmatch(value) else "invalid_name"


class RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # pragma: no cover - malformed log call; let logging report it
            return True
        cleaned = redact(message)
        if cleaned != message:
            record.msg = cleaned
            record.args = None
        return True


_FILTER = RedactingFilter()


def install_log_redaction() -> None:
    """Attach the redacting filter to JARVIS/uvicorn loggers and to existing handlers (idempotent)."""
    for name in ("", "jarvis", "uvicorn", "uvicorn.error", "uvicorn.access"):
        logger = logging.getLogger(name)
        if _FILTER not in logger.filters:
            logger.addFilter(_FILTER)
        for handler in logger.handlers:
            if _FILTER not in handler.filters:
                handler.addFilter(_FILTER)


class AuditLog:
    def __init__(self, db: Database, clock: Clock) -> None:
        self._db = db
        self._clock = clock

    def record(
        self,
        *,
        event_type: str,
        status: str,
        request_id: str | None = None,
        tool: str | None = None,
        provider: str | None = None,
        external: bool = False,
        error_code: str | None = None,
        agent: str | None = None,
        item_count: int | None = None,
    ) -> None:
        with self._db.transaction() as conn:
            conn.execute(
                "INSERT INTO audit_events (request_id, event_type, tool, status, provider, external,"
                " timestamp, error_code, agent, item_count) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    request_id,
                    safe_name(event_type),
                    safe_name(tool),
                    safe_name(status),
                    safe_name(provider),
                    1 if external else 0,
                    iso(self._clock()),
                    safe_name(error_code),
                    safe_name(agent),
                    int(item_count) if item_count is not None else None,
                ),
            )

    def recent(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._db.read() as conn:
            rows = conn.execute(
                "SELECT id, request_id, event_type, tool, status, provider, external, timestamp,"
                " error_code, agent, item_count FROM audit_events ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [{**dict(row), "external": bool(row["external"])} for row in rows]

    def summary(self) -> dict[str, int]:
        with self._db.read() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS total,"
                " SUM(CASE WHEN event_type = 'provider_call' THEN 1 ELSE 0 END) AS provider_calls,"
                " SUM(CASE WHEN event_type = 'provider_call' AND external = 1 THEN 1 ELSE 0 END)"
                "   AS external_provider_calls"
                " FROM audit_events"
            ).fetchone()
        return {
            "events_total": int(row["total"] or 0),
            "provider_calls": int(row["provider_calls"] or 0),
            "external_provider_calls": int(row["external_provider_calls"] or 0),
        }
