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


from ..tool_errors import ToolError, TransientToolError  # noqa: F401  (re-exported)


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
    conn: sqlite3.Connection | None  # None for non-transactional tools (they open short transactions)
    settings: Settings
    clock: Clock
    session_id: str | None = None
    external_provider: bool = False  # True when results will be sent to a cloud model
    approved: bool = False  # True when running after an explicit user confirmation
    services: Any = None  # 0.3 ServiceHub: folders, file index, desktop, browser, sandbox ...
    request_id: str | None = None
    run_id: str | None = None
    cancel: Any = None  # CancelToken
    lang: str = "en"
    db: Any = None  # Database, for tools that manage their own transactions
    preview: Any = None  # the preview the owner approved (dict), for tools that re-check their plan


Handler = Callable[[ToolContext, Any], dict[str, Any]]
Summarizer = Callable[[ToolContext, Any, str], str]
# A guard may tighten (never loosen) the static permission for specific arguments:
# returns ("deny" | "confirm", reason) or None.
Guard = Callable[[Any, Any], "tuple[str, str] | None"]


# Extra scopes that depend on the arguments or on the turn (e.g. EXTERNAL_DATA_TRANSFER with a cloud model).
ScopeFn = Callable[[Any, Any], "set[str]"]
# A preview shown in the approval dialog (e.g. the list of planned file operations).
Previewer = Callable[[ToolContext, Any, str], "dict[str, Any] | None"]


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
    # --- 0.3
    scopes: frozenset[str] = frozenset()
    scope_fn: ScopeFn | None = None
    transactional: bool = True  # False: runs in a worker thread outside a DB transaction
    timeout_s: float = 30.0
    preview: Previewer | None = None
    automation: bool = False  # refused while the emergency stop is latched
    category: str = "core"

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
        if spec.permission is not Permission.ALLOW and spec.summarize is None and (spec.scopes or spec.scope_fn):
            raise ValueError(f"scoped tool {spec.name} needs a summarize() for approval dialogs")
        if spec.permission is Permission.CONFIRM and spec.summarize is None:
            raise ValueError(f"CONFIRM tool {spec.name} needs a summarize() to show its target")
        self._tools[spec.name] = spec

    def get(self, name: str) -> ToolSpec | None:
        return self._tools.get(name)

    def names(self) -> list[str]:
        return sorted(self._tools)

    def schemas(self) -> list[dict[str, Any]]:
        return [self._tools[name].json_schema() for name in self.names()]
