"""clear_history - clears the current session's conversation (FR-05). Requires confirmation."""

from __future__ import annotations

from typing import Any

from .. import i18n
from .registry import ToolArgs, ToolContext, ToolError


class ClearHistoryArgs(ToolArgs):
    pass


def _count(ctx: ToolContext) -> int:
    if ctx.session_id is None:
        raise ToolError("no_session")
    row = ctx.conn.execute(
        "SELECT COUNT(*) AS n FROM messages WHERE session_id = ?", (ctx.session_id,)
    ).fetchone()
    return int(row["n"])


def clear_history(ctx: ToolContext, args: ClearHistoryArgs) -> dict[str, Any]:
    if ctx.session_id is None:
        raise ToolError("no_session")
    cur = ctx.conn.execute("DELETE FROM messages WHERE session_id = ?", (ctx.session_id,))
    return {"deleted_messages": cur.rowcount}


def summarize_clear_history(ctx: ToolContext, args: ClearHistoryArgs, lang: str) -> str:
    return i18n.t(lang, "summary_clear_history", n=_count(ctx))
