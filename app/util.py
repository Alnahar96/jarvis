"""Small shared helpers: clock, identifiers, canonical JSON, hashing, validation patterns."""

from __future__ import annotations

import hashlib
import json
import secrets
import uuid
from datetime import datetime, timezone
from typing import Any, Callable

Clock = Callable[[], datetime]

SESSION_ID_PATTERN = r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$"
APPROVAL_ID_PATTERN = r"^apr_[A-Za-z0-9_\-]{20,40}$"
IDEMPOTENCY_KEY_PATTERN = r"^[A-Za-z0-9_\-]{8,128}$"


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime) -> str:
    """UTC ISO-8601 string with second precision (storage format)."""
    if dt.tzinfo is None:
        raise ValueError("naive datetimes are not allowed")
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


def parse_iso(value: str) -> datetime:
    return datetime.fromisoformat(value)


def new_request_id() -> str:
    return "req_" + uuid.uuid4().hex


def new_session_id() -> str:
    return str(uuid.uuid4())


def new_approval_id() -> str:
    return "apr_" + secrets.token_urlsafe(18)


def canonical_json(data: Any) -> str:
    return json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)


def sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
