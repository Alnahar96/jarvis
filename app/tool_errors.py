"""Tool error types (kept in a leaf module so every subsystem can raise them without import cycles)."""

from __future__ import annotations

from typing import Any


class ToolError(Exception):
    """Expected, user-reportable tool failure with a stable code (e.g. not_found)."""

    def __init__(self, code: str, **detail: Any) -> None:
        super().__init__(code)
        self.code = code
        self.detail = detail


class TransientToolError(Exception):
    """Temporary failure; safe (read-only) tools may be retried once."""
