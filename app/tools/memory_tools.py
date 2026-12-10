"""Memory tools for agents/models: search, save (consent-gated), list, forget (confirmation)."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import Field, StrictInt, field_validator

from .. import i18n
from ..memory.sensitivity import classify, explicit_remember_intent
from ..memory.store import MemoryRefused, insert_memory, row_to_public, search_memories
from .registry import ToolArgs, ToolContext, ToolError, clean_text
from .tasks import MAX_ID

Category = Literal["conversation", "preference", "semantic", "episodic", "project", "task"]
WritableCategory = Literal["preference", "semantic", "project", "task"]


class SearchMemoryArgs(ToolArgs):
    query: str = Field(min_length=1, max_length=200)
    category: Category | None = None
    limit: Annotated[StrictInt, Field(ge=1, le=10)] = 5


class SaveMemoryArgs(ToolArgs):
    content: str = Field(min_length=1, max_length=1000)
    category: WritableCategory = "semantic"
    importance: float = Field(default=0.5, ge=0.0, le=1.0)

    @field_validator("content")
    @classmethod
    def _content(cls, value: str) -> str:
        return clean_text(value, allow_newlines=True)


class ListMemoriesArgs(ToolArgs):
    category: Category | None = None
    limit: Annotated[StrictInt, Field(ge=1, le=20)] = 10


class MemoryIdArgs(ToolArgs):
    memory_id: Annotated[StrictInt, Field(ge=1, le=MAX_ID)]


def _visible(item: dict[str, Any]) -> dict[str, Any]:
    """What a model sees: no internal fields."""
    return {k: item[k] for k in ("id", "category", "content", "created_at", "provenance") if k in item} | (
        {"score": item["score"]} if "score" in item else {})


def search_memory(ctx: ToolContext, args: SearchMemoryArgs) -> dict[str, Any]:
    found = search_memories(ctx.conn, args.query, now=ctx.clock(), k=args.limit,
                            categories=(args.category,) if args.category else None,
                            external_only=ctx.external_provider)
    return {"memories": [_visible(m) for m in found], "count": len(found),
            "note": "Only memories authorized for this provider are visible." if ctx.external_provider else None}


def list_memories(ctx: ToolContext, args: ListMemoriesArgs) -> dict[str, Any]:
    filters, params = [], []
    if args.category:
        filters.append("category = ?")
        params.append(args.category)
    if ctx.external_provider:
        filters.append("allow_external = 1 AND sensitive = 0")
    where = ("WHERE " + " AND ".join(filters)) if filters else ""
    rows = ctx.conn.execute(f"SELECT * FROM memories {where} ORDER BY updated_at DESC LIMIT ?",  # noqa: S608
                            (*params, args.limit)).fetchall()
    return {"memories": [_visible(row_to_public(r)) for r in rows], "count": len(rows)}


def save_memory(ctx: ToolContext, args: SaveMemoryArgs) -> dict[str, Any]:
    try:
        return insert_memory(ctx.conn, now=ctx.clock(), content=args.content, category=args.category,
                             provenance="user_confirmed" if ctx.approved else "user_explicit",
                             importance=args.importance, share_default=ctx.settings.memory_share_default,
                             consent=ctx.approved) | {"content": args.content}
    except MemoryRefused as exc:
        raise ToolError(exc.code) from None


def forget_memory(ctx: ToolContext, args: MemoryIdArgs) -> dict[str, Any]:
    row = ctx.conn.execute("SELECT note_id FROM memories WHERE id = ?", (args.memory_id,)).fetchone()
    if row is None:
        raise ToolError("not_found")
    if row["note_id"] is not None:
        ctx.conn.execute("DELETE FROM notes WHERE id = ?", (row["note_id"],))
    ctx.conn.execute("DELETE FROM memories WHERE id = ?", (args.memory_id,))
    return {"memory_id": args.memory_id, "status": "forgotten"}


def guard_save_memory(args: SaveMemoryArgs, turn: Any) -> tuple[str, str] | None:
    sensitivity = classify(args.content)
    if sensitivity.level == "secret":
        return ("deny", "secret_not_stored")
    if sensitivity.level == "sensitive":
        return ("confirm", "sensitive_consent")
    if not explicit_remember_intent(getattr(turn, "user_message", "")):
        return ("confirm", "memory_consent")  # the model wants to remember something the user did not ask for
    return None


def summarize_save_memory(ctx: ToolContext, args: SaveMemoryArgs, lang: str) -> str:
    sensitivity = classify(args.content)
    if sensitivity.level == "sensitive":
        kind = i18n.t(lang, f"sensitivity_{sensitivity.category}", default=sensitivity.category or "")
        return i18n.t(lang, "summary_save_sensitive", kind=kind, text=args.content[:120])
    category = i18n.t(lang, f"category_{args.category}", default=args.category)
    return i18n.t(lang, "summary_save_memory", category=category, text=args.content[:120])


def summarize_forget_memory(ctx: ToolContext, args: MemoryIdArgs, lang: str) -> str:
    row = ctx.conn.execute("SELECT content FROM memories WHERE id = ?", (args.memory_id,)).fetchone()
    if row is None:
        raise ToolError("not_found")
    text = row["content"] if len(row["content"]) <= 80 else row["content"][:79] + "…"
    return i18n.t(lang, "summary_forget_memory", id=args.memory_id, text=text)
