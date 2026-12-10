"""Tool specification, typed argument base class and registry."""

from __future__ import annotations

import sqlite3
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ConfigDict

from ..config import Settings
from ..policy import Permission
from ..util import Clock


class ToolError(Exception):
    """Expected, user-reportable tool failure with a stable code (e.g. not_found)."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class TransientToolError(Exception):
    """Temporary failure; safe (read-only) tools may be retried once."""


class ToolArgs(BaseModel):
    """Base for tool arguments: unknown fields are rejected, arguments are immutable."""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)


def clean_text(value: str, *, allow_newlines: bool) -> str:
    """NFC-normalize and reject control characters (Unicode text itself is preserved)."""
    value = unicodedata.normalize("NFC", value).strip()
    allowed = {"\n", "\t"} if allow_newlines else set()
    for char in value:
        if unicodedata.category(char) == "Cc" and char not in allowed:
            raise ValueError("control characters are not allowed")
    if not value:
        raise ValueError("must not be empty")
    return value


@dataclass
class ToolContext:
    conn: sqlite3.Connection
    settings: Settings
    clock: Clock
    session_id: str | None = None
    external_provider: bool = False  # True when results will be sent to a cloud model
    approved: bool = False  # True when running after an explicit user confirmation


Handler = Callable[[ToolContext, Any], dict[str, Any]]
Summarizer = Callable[[ToolContext, Any, str], str]
# A guard may tighten (never loosen) the static permission for specific arguments:
# returns ("deny" | "confirm", reason) or None.
Guard = Callable[[Any, Any], "tuple[str, str] | None"]


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    args_model: type[ToolArgs]
    permission: Permission
    mutating: bool
    handler: Handler
    summarize: Summarizer | None = None
    guard: Guard | None = None

    def json_schema(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "input_schema": self.args_model.model_json_schema(),
        }


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, ToolSpec] = {}

    def register(self, spec: ToolSpec) -> None:
        if spec.name in self._tools:
            raise ValueError(f"tool already registered: {spec.name}")
        if spec.permission is Permission.CONFIRM and spec.summarize is None:
            raise ValueError(f"CONFIRM tool {spec.name} needs a summarize() to show its target")
        self._tools[spec.name] = spec

    def get(self, name: str) -> ToolSpec | None:
        return self._tools.get(name)

    def names(self) -> list[str]:
        return sorted(self._tools)

    def schemas(self) -> list[dict[str, Any]]:
        return [self._tools[name].json_schema() for name in self.names()]
