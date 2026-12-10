"""Connection-level memory operations (usable inside tool transactions and migrations)."""

from __future__ import annotations

import math
import re
import sqlite3
from datetime import datetime
from typing import Any

from ..util import iso, parse_iso
from .embeddings import HASHING_MODEL, cosine, decode, encode, hashing_embed
from .sensitivity import classify
from .text import content_hash, fold, tokens

CATEGORIES = ("conversation", "preference", "semantic", "episodic", "project", "task")
USER_CATEGORIES = ("preference", "semantic", "project", "task")
PROVENANCES = ("user_explicit", "user_confirmed", "conversation_summary", "system_action", "model_suggested",
               "migrated_note")
NEAR_DUPLICATE_THRESHOLD = 0.93

_AR_PREFIX = re.compile(r"^(?:وال|بال|كال|فال|لل|ال)")
_AR_SUFFIX = re.compile(r"(?:ها|ات|ون|ين|يه|ه)$")
_PREFERENCE_HINT = re.compile(
    r"(?i)\b(prefer\w*|i like|i love|i hate|favou?rite|bevorzug\w*|ich mag|lieblings\w*|mag ich)\b|"
    r"(?:أفضل|افضل|أحب|احب|أكره|اكره|المفضل)"
)


class MemoryRefused(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _ar_stem(token: str) -> str:
    if not ("ء" <= token[:1] <= "ي"):
        return token
    stem = _AR_PREFIX.sub("", token) if len(token) > 4 else token
    stem = _AR_SUFFIX.sub("", stem) if len(stem) > 4 else stem
    return stem


def search_text(content: str) -> str:
    folded = fold(content)
    stems = {_ar_stem(t) for t in folded.split()} - set(folded.split())
    return folded + (" " + " ".join(sorted(stems)) if stems else "")


def guess_category(text: str) -> str:
    return "preference" if _PREFERENCE_HINT.search(text) else "semantic"


def fts_available(conn: sqlite3.Connection) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'memories_fts'"
    ).fetchone() is not None


def fts_query(text: str) -> str | None:
    """Tolerant OR query: whole tokens plus 5-character prefixes for long words (light stemming)."""
    terms: list[str] = []
    for token in tokens(text)[:16]:
        token = _ar_stem(token)
        clean = token.replace('"', "")
        if not clean:
            continue
        terms.append(f'"{clean}"')
        if len(clean) >= 6:
            terms.append(f'"{clean[:5]}"*')
    return " OR ".join(dict.fromkeys(terms)) or None


def row_to_public(row: sqlite3.Row, *, score: float | None = None) -> dict[str, Any]:
    data = {
        "id": row["id"],
        "category": row["category"],
        "content": row["content"],
        "provenance": row["provenance"],
        "importance": row["importance"],
        "sensitive": bool(row["sensitive"]),
        "sensitivity": row["sensitivity"],
        "allow_external": bool(row["allow_external"]),
        "note_id": row["note_id"],
        "session_id": row["session_id"],
        "source_ref": row["source_ref"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "last_accessed_at": row["last_accessed_at"],
        "access_count": row["access_count"],
        "expires_at": row["expires_at"],
    }
    if score is not None:
        data["score"] = round(score, 4)
    return data


def insert_memory(
    conn: sqlite3.Connection,
    *,
    now: datetime,
    content: str,
    category: str,
    provenance: str,
    importance: float = 0.5,
    allow_external: bool | None = None,
    share_default: bool = False,
    consent: bool = False,
    note_id: int | None = None,
    session_id: str | None = None,
    source_ref: str | None = None,
    expires_at: str | None = None,
    dedupe: bool = True,
) -> dict[str, Any]:
    if category not in CATEGORIES or provenance not in PROVENANCES:
        raise ValueError("invalid memory category or provenance")
    sensitivity = classify(content)
    if sensitivity.level == "secret":
        raise MemoryRefused("secret_not_stored")
    if sensitivity.level == "sensitive" and not consent:
        raise MemoryRefused("consent_required")
    digest = content_hash(content)
    if dedupe:
        row = conn.execute("SELECT id FROM memories WHERE content_hash = ? AND category = ?",
                           (digest, category)).fetchone()
        if row is not None:
            return {"memory_id": row["id"], "duplicate": True, "category": category}
        near = near_duplicate(conn, content, category)
        if near is not None:
            return {"memory_id": near, "duplicate": True, "near_duplicate": True, "category": category}
    sensitive = sensitivity.level == "sensitive"
    share = allow_external if allow_external is not None else (share_default and not sensitive)
    if sensitive and allow_external is None:
        share = False
    stamp = iso(now)
    cur = conn.execute(
        "INSERT INTO memories (category, content, search_text, content_hash, provenance, source_ref, note_id,"
        " session_id, importance, sensitive, sensitivity, allow_external, embedding, embedding_model,"
        " created_at, updated_at, access_count, expires_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,0,?)",
        (category, content, search_text(content), digest, provenance, source_ref, note_id, session_id,
         max(0.0, min(1.0, float(importance))), 1 if sensitive else 0, sensitivity.category,
         1 if share else 0, encode(hashing_embed(content)), HASHING_MODEL, stamp, stamp, expires_at),
    )
    return {"memory_id": cur.lastrowid, "duplicate": False, "category": category,
            "sensitive": sensitive, "allow_external": bool(share)}


def near_duplicate(conn: sqlite3.Connection, content: str, category: str) -> int | None:
    vector = hashing_embed(content)
    if not vector:
        return None
    candidate_ids: list[int] = []
    query = fts_query(content)
    if query and fts_available(conn):
        candidate_ids = [r[0] for r in conn.execute(
            "SELECT rowid FROM memories_fts WHERE memories_fts MATCH ? LIMIT 20", (query,)).fetchall()]
    else:
        candidate_ids = [r[0] for r in conn.execute(
            "SELECT id FROM memories WHERE category = ? ORDER BY id DESC LIMIT 200", (category,)).fetchall()]
    if not candidate_ids:
        return None
    marks = ",".join("?" * len(candidate_ids))
    rows = conn.execute(f"SELECT id, embedding FROM memories WHERE category = ? AND id IN ({marks})",  # noqa: S608
                        (category, *candidate_ids)).fetchall()
    for row in rows:
        if cosine(vector, decode(row["embedding"])) >= NEAR_DUPLICATE_THRESHOLD:
            return int(row["id"])
    return None


def search_memories(
    conn: sqlite3.Connection,
    query: str,
    *,
    now: datetime,
    k: int = 5,
    categories: tuple[str, ...] | None = None,
    external_only: bool = False,
    min_score: float = 0.12,
) -> list[dict[str, Any]]:
    """Hybrid ranking: semantic (hashing embeddings) + FTS5 bm25 + recency + importance + usage."""
    filters = ["(expires_at IS NULL OR expires_at > ?)"]
    params: list[Any] = [iso(now)]
    if categories:
        filters.append(f"category IN ({','.join('?' * len(categories))})")
        params.extend(categories)
    if external_only:
        filters.append("allow_external = 1 AND sensitive = 0")
    where = " AND ".join(filters)

    fts_scores: dict[int, float] = {}
    match = fts_query(query)
    use_fts = fts_available(conn)
    if match and use_fts:
        rows = conn.execute(
            "SELECT rowid, bm25(memories_fts) AS rank FROM memories_fts WHERE memories_fts MATCH ?"
            " ORDER BY rank LIMIT 100", (match,)).fetchall()
        raw = {int(r["rowid"]): -float(r["rank"]) for r in rows}
        top = max(raw.values(), default=0.0)
        fts_scores = {i: (v / top if top > 0 else 0.0) for i, v in raw.items()}

    total = conn.execute(f"SELECT COUNT(*) FROM memories WHERE {where}", params).fetchone()[0]  # noqa: S608
    if total <= 2000:
        rows = conn.execute(f"SELECT * FROM memories WHERE {where}", params).fetchall()  # noqa: S608
    else:
        ids = list(fts_scores)[:100]
        recent = conn.execute(f"SELECT * FROM memories WHERE {where} ORDER BY updated_at DESC LIMIT 300",  # noqa: S608
                              params).fetchall()
        extra = conn.execute(
            f"SELECT * FROM memories WHERE {where} AND id IN ({','.join('?' * len(ids)) or 'NULL'})",  # noqa: S608
            (*params, *ids)).fetchall() if ids else []
        rows = list({r["id"]: r for r in [*recent, *extra]}.values())

    q_vector = hashing_embed(query)
    q_tokens = set(tokens(query))
    scored: list[tuple[float, sqlite3.Row]] = []
    for row in rows:
        semantic = cosine(q_vector, decode(row["embedding"])) if row["embedding_model"] == HASHING_MODEL else 0.0
        lexical = fts_scores.get(row["id"], 0.0)
        if not use_fts and q_tokens:  # LIKE-style fallback without FTS5
            overlap = q_tokens & set(tokens(row["content"]))
            lexical = len(overlap) / len(q_tokens)
        if semantic < 0.08 and lexical <= 0.0:
            continue  # no textual relation at all: recency/importance alone never qualify
        age_days = max(0.0, (now - parse_iso(row["updated_at"])).total_seconds() / 86400)
        recency = 0.5 ** (age_days / 30.0)
        usage = min(1.0, math.log1p(row["access_count"] or 0) / 3.0)
        score = (0.45 * max(semantic, 0.0) + 0.30 * lexical + 0.10 * recency + 0.10 * row["importance"]
                 + 0.05 * usage + (0.03 if row["category"] == "preference" else 0.0))
        if score >= min_score:
            scored.append((score, row))
    scored.sort(key=lambda item: item[0], reverse=True)
    return [row_to_public(row, score=score) for score, row in scored[:k]]


def touch(conn: sqlite3.Connection, ids: list[int], now: datetime) -> None:
    if ids:
        conn.execute(
            f"UPDATE memories SET last_accessed_at = ?, access_count = access_count + 1"  # noqa: S608
            f" WHERE id IN ({','.join('?' * len(ids))})", (iso(now), *ids))
