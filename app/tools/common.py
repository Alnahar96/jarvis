"""Helpers shared by the 0.3 tool modules."""

from __future__ import annotations

import re
from typing import Any

from pydantic import Field, field_validator

from ..policy import Permission
from ..tool_errors import ToolError
from .registry import ToolArgs, ToolContext, ToolSpec

VirtualPath = Field(min_length=1, max_length=1024, description="Virtual path '<folder-label>/<relative/path>'")


def hub(ctx: ToolContext) -> Any:
    if ctx.services is None:
        raise ToolError("service_unavailable")
    return ctx.services


def check_cancel(ctx: ToolContext) -> None:
    if ctx.cancel is not None:
        ctx.cancel.raise_if_cancelled()


def content_allowed(ctx: ToolContext, folder: Any) -> bool:
    """Document content may go to a cloud model only for folders the owner marked 'external AI allowed'."""
    return (not ctx.external_provider) or bool(getattr(folder, "external_ai", False))


WITHHELD = {"content_withheld": True, "reason": "folder_not_shared_with_cloud_ai",
            "how_to_enable": "Folder manager: allow 'external AI' for this folder, or use the local fake provider."}


def make(name: str, description: str, args: type[ToolArgs], handler: Any, *, permission: Permission = Permission.ALLOW,
         mutating: bool = False, scopes: tuple[str, ...] = (), summarize: Any = None, guard: Any = None,
         preview: Any = None, timeout_s: float = 60.0, automation: bool = False, scope_fn: Any = None,
         category: str = "files", transactional: bool = False) -> ToolSpec:
    return ToolSpec(name=name, description=description, args_model=args, permission=permission, mutating=mutating,
                    handler=handler, summarize=summarize, guard=guard, scopes=frozenset(scopes), scope_fn=scope_fn,
                    transactional=transactional, timeout_s=timeout_s, preview=preview, automation=automation,
                    category=category)


def page_range(value: str | None) -> tuple[int, int] | None:
    if not value:
        return None
    match = re.fullmatch(r"\s*(\d{1,5})\s*(?:-\s*(\d{1,5}))?\s*", value)
    if not match:
        raise ToolError("invalid_page_range")
    start = int(match.group(1))
    end = int(match.group(2) or start)
    if end < start or end - start > 500:
        raise ToolError("invalid_page_range")
    return start, end


class PathArgs(ToolArgs):
    path: str = VirtualPath

    @field_validator("path")
    @classmethod
    def _no_control(cls, value: str) -> str:
        if any(ord(c) < 32 for c in value):
            raise ValueError("control characters are not allowed")
        return value
