"""Incremental document index for authorized folders.

- Walks a folder without following links that leave it, skips protected files and bulky tool folders.
- A file is re-extracted only when its size/mtime changed AND its SHA-256 changed (touch-only changes are
  cheap). Deleted files are removed from the index after a complete walk.
- Text is chunked (~1200 chars, page/slide/sheet/line kept) and stored with FTS5 terms and a local hashing
  embedding, so search and question answering send only the few relevant chunks to a model - never whole
  documents, and nothing at all for folders that are not authorized for external AI.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..config import Settings
from ..db import Database
from ..memory.embeddings import cosine, decode, encode, hashing_embed
from ..memory.store import fts_query, search_text
from ..permissions.paths import Folder, FolderStore, PathGuard, Resolved, is_protected_name
from ..tool_errors import ToolError
from ..untrusted import injection_signals
from ..util import Clock, iso
from .extract import Extracted, ExtractionError, extract, kind_for

SKIP_DIRS = {".git", ".hg", ".svn", "node_modules", ".venv", "venv", "env", "__pycache__", ".mypy_cache",
             ".pytest_cache", ".ruff_cache", ".idea", ".vs", ".vscode", "dist", "build", ".tox", ".next",
             "target", ".gradle", "obj", ".cache", "site-packages", "$recycle.bin", "system volume information"}
CHUNK_CHARS = 1200
CHUNK_OVERLAP = 200


@dataclass
class IndexReport:
    folder: str
    scanned: int = 0
    added: int = 0
    updated: int = 0
    unchanged: int = 0
    removed: int = 0
    errors: int = 0
    too_large: int = 0
    truncated: bool = False
    cancelled: bool = False
    seconds: float = 0.0
    error_files: list[dict[str, str]] = field(default_factory=list)

    def public(self) -> dict[str, Any]:
        return {k: v for k, v in self.__dict__.items()}


def sha256_file(path: Path, cancel: Any = None) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            digest.update(block)
            if cancel is not None:
                cancel.raise_if_cancelled()
    return digest.hexdigest()


def chunk_pages(doc: Extracted) -> list[dict[str, Any]]:
    chunks: list[dict[str, Any]] = []
    for page in doc.pages:
        text = page.text.strip()
        if not text:
            continue
        start = 0
        while start < len(text):
            end = min(len(text), start + CHUNK_CHARS)
            if end < len(text):  # prefer a paragraph or sentence boundary
                cut = max(text.rfind("\n", start + CHUNK_CHARS // 2, end),
                          text.rfind(". ", start + CHUNK_CHARS // 2, end))
                if cut > start:
                    end = cut + 1
            piece = text[start:end].strip()
            if piece:
                chunks.append({"page": page.number, "section": page.section, "kind": "text", "text": piece})
            if end >= len(text):
                break
            start = max(end - CHUNK_OVERLAP, start + 1)
    for table in doc.tables[:30]:
        rows = table.rows[:60]
        body = "\n".join(" | ".join(cell for cell in row) for row in rows)
        if body.strip():
            chunks.append({"page": table.page, "section": table.title, "kind": "table", "text": body[:4000]})
    return chunks


class FileIndex:
    def __init__(self, db: Database, settings: Settings, clock: Clock, folders: FolderStore, guard: PathGuard,
                 ocr: Any = None) -> None:
        self.db = db
        self.settings = settings
        self.clock = clock
        self.folders = folders
        self.guard = guard
        self.ocr = ocr
        self._vectors: dict[int, Any] = {}
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ walking
    def walk(self, folder: Folder, *, cancel: Any = None, max_files: int | None = None,
             start: Path | None = None) -> tuple[list[tuple[Path, str, os.stat_result]], bool]:
        limit = max_files or self.settings.index_max_files
        found: list[tuple[Path, str, os.stat_result]] = []
        stack = [str(start or folder.path)]
        root = folder.path
        while stack:
            current = stack.pop()
            try:
                entries = sorted(os.scandir(current), key=lambda e: e.name.lower())
            except OSError:
                continue
            for entry in entries:
                if cancel is not None:
                    cancel.raise_if_cancelled()
                if not self.guard.is_listable(entry, folder):
                    continue
                try:
                    if entry.is_dir(follow_symlinks=False):
                        if entry.name.lower() not in SKIP_DIRS and not entry.name.startswith("."):
                            stack.append(entry.path)
                        continue
                    if not entry.is_file(follow_symlinks=False):
                        continue
                    st = entry.stat(follow_symlinks=False)
                except OSError:
                    continue
                rel = Path(os.path.relpath(entry.path, root)).as_posix()
                found.append((Path(entry.path), rel, st))
                if len(found) >= limit:
                    return found, True
        return found, False

    # ------------------------------------------------------------------ indexing
    def refresh_folder(self, folder: Folder, *, cancel: Any = None, force: bool = False,
                       time_budget_s: float | None = None) -> IndexReport:
        started = time.monotonic()
        budget = time_budget_s or self.settings.index_time_budget_s
        report = IndexReport(folder=folder.label)
        files, truncated = self.walk(folder, cancel=cancel)
        report.truncated = truncated
        with self.db.read() as conn:
            existing = {r["rel_path"]: r for r in conn.execute(
                "SELECT id, rel_path, size, mtime, sha256, status FROM documents WHERE folder_id = ?", (folder.id,))}
        seen: set[str] = set()
        for path, rel, st in files:
            if cancel is not None and cancel.cancelled:
                report.cancelled = True
                break
            if time.monotonic() - started > budget:
                report.truncated = True
                break
            seen.add(rel)
            report.scanned += 1
            old = existing.get(rel)
            if old is not None and not force and old["size"] == st.st_size and abs(old["mtime"] - st.st_mtime) < 1e-6:
                report.unchanged += 1
                continue
            try:
                outcome = self._index_one(folder, path, rel, st, old, force=force, cancel=cancel)
            except ToolError as exc:
                if exc.code in ("cancelled", "emergency_stop"):
                    report.cancelled = True
                    break
                outcome = "error"
            if outcome == "added":
                report.added += 1
            elif outcome == "updated":
                report.updated += 1
            elif outcome == "unchanged":
                report.unchanged += 1
            elif outcome == "too_large":
                report.too_large += 1
            elif outcome == "error":
                report.errors += 1
                if len(report.error_files) < 20:
                    with self.db.read() as conn:
                        row = conn.execute("SELECT error FROM documents WHERE folder_id = ? AND rel_path = ?",
                                           (folder.id, rel)).fetchone()
                    report.error_files.append({"path": f"{folder.label}/{rel}", "error": (row["error"] if row else "")})
        if not report.truncated and not report.cancelled:
            gone = [r["id"] for rel, r in existing.items() if rel not in seen]
            if gone:
                with self.db.transaction() as conn:
                    conn.executemany("DELETE FROM documents WHERE id = ?", [(i,) for i in gone])
                report.removed = len(gone)
            self.folders.mark_indexed(folder.id)
        with self._lock:
            self._vectors.clear()
        report.seconds = round(time.monotonic() - started, 2)
        return report

    def _index_one(self, folder: Folder, path: Path, rel: str, st: os.stat_result, old: Any, *, force: bool,
                   cancel: Any) -> str:
        name = path.name
        ext = (path.suffix or "").lower()
        kind = kind_for(path) or "other"
        too_large = st.st_size > self.settings.file_max_mb * 1024 * 1024
        sha = None if too_large else sha256_file(path, cancel)
        if old is not None and not force and sha and old["sha256"] == sha and old["status"] != "error":
            with self.db.transaction() as conn:
                conn.execute("UPDATE documents SET mtime = ?, size = ? WHERE id = ?", (st.st_mtime, st.st_size, old["id"]))
            return "unchanged"
        extracted: Extracted | None = None
        status, error = "metadata", None
        if too_large:
            error = "too_large"
        elif kind != "other":
            try:
                extracted = extract(path, ocr=self.ocr, ocr_languages=self.settings.ocr_languages)
                status = "indexed"
            except ExtractionError as exc:
                status, error = "error", exc.code
        self._store(folder, rel, name, ext, kind, st, sha, extracted, status, error)
        if too_large:
            return "too_large"
        if status == "error":
            return "error"
        return "added" if old is None else "updated"

    def _store(self, folder: Folder, rel: str, name: str, ext: str, kind: str, st: os.stat_result, sha: str | None,
               doc: Extracted | None, status: str, error: str | None) -> int:
        chunks = chunk_pages(doc) if doc is not None else []
        flagged = bool(doc is not None and injection_signals(doc.text[:200_000]))
        meta = None
        if doc is not None:
            meta = json.dumps({"metadata": doc.metadata, "outline": doc.outline[:200], "warnings": doc.warnings,
                               "tables": len(doc.tables), "unit": doc.page_unit}, ensure_ascii=False, default=str)
        language = None
        if doc is not None and doc.text:
            from ..i18n import detect_language
            language = detect_language(doc.text[:4000])
        now = iso(self.clock())
        with self.db.transaction() as conn:
            conn.execute("DELETE FROM documents WHERE folder_id = ? AND rel_path = ?", (folder.id, rel))
            cur = conn.execute(
                "INSERT INTO documents (folder_id, rel_path, name, ext, kind, size, mtime, sha256, status, error,"
                " title, language, pages, ocr_used, injection_flag, meta_json, indexed_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (folder.id, rel, name, ext, kind, st.st_size, st.st_mtime, sha, status, error,
                 doc.title if doc else None, language, len(doc.pages) if doc else None,
                 int(doc.ocr_used) if doc else 0, int(flagged), meta, now),
            )
            doc_id = int(cur.lastrowid)  # type: ignore[arg-type]
            conn.executemany(
                "INSERT INTO doc_chunks (document_id, ord, page, section, kind, text, search_text, embedding)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                [(doc_id, i, c["page"], c["section"], c["kind"], c["text"],
                  search_text(f"{name} {c['section'] or ''} {c['text']}"), encode(hashing_embed(c["text"])))
                 for i, c in enumerate(chunks)],
            )
        return doc_id

    def ensure(self, resolved: Resolved, *, cancel: Any = None) -> dict[str, Any]:
        """The index row for one file, (re)indexing it now if it is new or changed."""
        if not resolved.path.is_file():
            raise ToolError("not_a_file")
        st = resolved.path.stat()
        with self.db.read() as conn:
            row = conn.execute("SELECT * FROM documents WHERE folder_id = ? AND rel_path = ?",
                               (resolved.folder.id, resolved.rel)).fetchone()
        if row is None or row["size"] != st.st_size or abs(row["mtime"] - st.st_mtime) > 1e-6:
            self._index_one(resolved.folder, resolved.path, resolved.rel, st, row, force=False, cancel=cancel)
            with self._lock:
                self._vectors.clear()
            with self.db.read() as conn:
                row = conn.execute("SELECT * FROM documents WHERE folder_id = ? AND rel_path = ?",
                                   (resolved.folder.id, resolved.rel)).fetchone()
        assert row is not None
        return self.doc_public(row, resolved.folder)

    # ------------------------------------------------------------------ reading
    def doc_public(self, row: Any, folder: Folder | None = None) -> dict[str, Any]:
        folder = folder or self.folders.get(row["folder_id"])
        meta = json.loads(row["meta_json"]) if row["meta_json"] else {}
        return {
            "id": row["id"], "path": f"{folder.label}/{row['rel_path']}" if folder else row["rel_path"],
            "name": row["name"], "kind": row["kind"], "size": row["size"], "status": row["status"],
            "error": row["error"], "title": row["title"], "language": row["language"], "pages": row["pages"],
            "unit": meta.get("unit", "part"), "ocr_used": bool(row["ocr_used"]),
            "injection_warning": bool(row["injection_flag"]), "warnings": meta.get("warnings", []),
            "metadata": meta.get("metadata", {}), "tables": meta.get("tables", 0),
            "outline": meta.get("outline", [])[:40], "external_ai": bool(folder.external_ai) if folder else False,
            "modified": iso_from_ts(row["mtime"]),
        }

    def chunks(self, doc_id: int, *, pages: tuple[int, int] | None = None, kind: str | None = None) -> list[Any]:
        sql = "SELECT id, ord, page, section, kind, text FROM doc_chunks WHERE document_id = ?"
        params: list[Any] = [doc_id]
        if pages:
            sql += " AND page BETWEEN ? AND ?"
            params += [pages[0], pages[1]]
        if kind:
            sql += " AND kind = ?"
            params.append(kind)
        with self.db.read() as conn:
            return conn.execute(sql + " ORDER BY ord", params).fetchall()

    def text_of(self, doc_id: int, *, max_chars: int, pages: tuple[int, int] | None = None) -> tuple[str, bool]:
        parts, total, last_page = [], 0, object()
        for chunk in self.chunks(doc_id, pages=pages, kind="text"):
            piece = chunk["text"]
            if chunk["page"] != last_page:
                piece = f"[p. {chunk['page']}]\n{piece}" if chunk["page"] is not None else piece
                last_page = chunk["page"]
            elif parts:  # drop the overlap with the previous chunk of the same page
                piece = piece[CHUNK_OVERLAP:] if len(piece) > CHUNK_OVERLAP else piece
            if total + len(piece) > max_chars:
                parts.append(piece[: max(0, max_chars - total)])
                return "\n".join(parts), True
            parts.append(piece)
            total += len(piece)
        return "\n".join(parts), False

    # ------------------------------------------------------------------ search
    def _vector(self, chunk_id: int, raw: str | None) -> Any:
        with self._lock:
            vec = self._vectors.get(chunk_id)
            if vec is None and raw:
                vec = decode(raw)
                if len(self._vectors) < 200_000:
                    self._vectors[chunk_id] = vec
            return vec

    def search(self, query: str, *, folder_ids: list[int] | None = None, exts: list[str] | None = None,
               mode: str = "auto", limit: int = 10, doc_ids: list[int] | None = None) -> list[dict[str, Any]]:
        folders = {f.id: f for f in self.folders.list()}
        allowed = [fid for fid in (folder_ids or list(folders)) if fid in folders]
        if not allowed:
            return []
        marks = ",".join("?" * len(allowed))
        ext_sql, ext_params = "", []
        if exts:
            norm = [e.lower() if e.startswith(".") else f".{e.lower()}" for e in exts][:10]
            ext_sql = f" AND d.ext IN ({','.join('?' * len(norm))})"
            ext_params = norm
        doc_sql, doc_params = "", []
        if doc_ids:
            doc_sql = f" AND d.id IN ({','.join('?' * len(doc_ids))})"
            doc_params = list(doc_ids)
        scores: dict[int, dict[str, Any]] = {}

        def bump(doc_id: int, score: float, how: str, chunk: Any = None) -> None:
            entry = scores.setdefault(doc_id, {"score": 0.0, "how": set(), "chunk": None, "chunk_score": -1.0})
            entry["score"] = max(entry["score"], score) + (0.05 if how not in entry["how"] and entry["how"] else 0)
            entry["how"].add(how)
            if chunk is not None and score > entry["chunk_score"]:
                entry["chunk"], entry["chunk_score"] = chunk, score

        with self.db.read() as conn:
            if mode in ("auto", "name") and query.strip():
                words = [w for w in re.split(r"[\s_\-./]+", query.lower()) if len(w) >= 2][:6] or [query.lower()]
                like = " AND ".join("lower(d.rel_path) LIKE ?" for _ in words)
                rows = conn.execute(
                    f"SELECT d.id FROM documents d WHERE d.folder_id IN ({marks}){ext_sql}{doc_sql} AND {like} LIMIT 200",
                    [*allowed, *ext_params, *doc_params, *[f"%{w}%" for w in words]]).fetchall()
                for r in rows:
                    bump(r["id"], 0.9, "name")
            if mode == "name" and not query.strip() and exts:
                for r in conn.execute(f"SELECT d.id FROM documents d WHERE d.folder_id IN ({marks}){ext_sql} LIMIT 200",
                                      [*allowed, *ext_params]):
                    bump(r["id"], 0.5, "extension")
            if mode in ("auto", "content", "semantic") and query.strip():
                q = fts_query(query)
                has_fts = conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'doc_chunks_fts'").fetchone()
                if q and has_fts and mode != "semantic":
                    try:
                        rows = conn.execute(
                            f"SELECT c.id, c.document_id, c.page, c.section, c.text FROM doc_chunks_fts f"
                            f" JOIN doc_chunks c ON c.id = f.rowid JOIN documents d ON d.id = c.document_id"
                            f" WHERE doc_chunks_fts MATCH ? AND d.folder_id IN ({marks}){ext_sql}{doc_sql}"
                            f" ORDER BY bm25(doc_chunks_fts) LIMIT 300", [q, *allowed, *ext_params, *doc_params]).fetchall()
                    except sqlite3.OperationalError:
                        rows = []
                    for rank, r in enumerate(rows):
                        bump(r["document_id"], 0.75 / (1 + rank * 0.02), "content", r)
                if mode in ("auto", "semantic", "content"):
                    qvec = hashing_embed(query)
                    rows = conn.execute(
                        f"SELECT c.id, c.document_id, c.page, c.section, c.text, c.embedding FROM doc_chunks c"
                        f" JOIN documents d ON d.id = c.document_id WHERE d.folder_id IN ({marks}){ext_sql}{doc_sql}"
                        f" LIMIT 60000", [*allowed, *ext_params, *doc_params]).fetchall()
                    best: list[tuple[float, Any]] = []
                    for r in rows:
                        sim = cosine(qvec, self._vector(r["id"], r["embedding"]))
                        if sim >= 0.12:
                            best.append((sim, r))
                    best.sort(key=lambda x: x[0], reverse=True)
                    for sim, r in best[:300]:
                        bump(r["document_id"], min(1.0, 0.2 + sim), "semantic", r)
            if not scores:
                return []
            ids = list(scores)
            docs = {r["id"]: r for r in conn.execute(
                f"SELECT * FROM documents WHERE id IN ({','.join('?' * len(ids))})", ids)}
        ranked = sorted(scores.items(), key=lambda kv: kv[1]["score"], reverse=True)[:limit]
        hits = []
        for doc_id, info in ranked:
            row = docs.get(doc_id)
            if row is None:
                continue
            folder = folders[row["folder_id"]]
            chunk = info["chunk"]
            hits.append({
                "path": f"{folder.label}/{row['rel_path']}", "name": row["name"], "kind": row["kind"],
                "score": round(info["score"], 3), "match": sorted(info["how"]), "title": row["title"],
                "page": chunk["page"] if chunk is not None else None,
                "section": chunk["section"] if chunk is not None else None,
                "snippet": _snippet(chunk["text"], query) if chunk is not None else None,
                "size": row["size"], "modified": iso_from_ts(row["mtime"]), "status": row["status"],
                "external_ai": folder.external_ai,
            })
        return hits

    def relevant_chunks(self, doc_ids: list[int], query: str, *, max_chars: int, per_doc_min: int = 1
                        ) -> list[dict[str, Any]]:
        """Top chunks for a question across documents, within a character budget (never whole documents)."""
        qvec = hashing_embed(query)
        q = fts_query(query)
        with self.db.read() as conn:
            marks = ",".join("?" * len(doc_ids))
            rows = conn.execute(f"SELECT id, document_id, ord, page, section, kind, text, embedding FROM doc_chunks"
                                f" WHERE document_id IN ({marks})", doc_ids).fetchall()
            lexical: dict[int, float] = {}
            if q and conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'doc_chunks_fts'").fetchone():
                try:
                    for rank, r in enumerate(conn.execute(
                            f"SELECT c.id FROM doc_chunks_fts f JOIN doc_chunks c ON c.id = f.rowid"
                            f" WHERE doc_chunks_fts MATCH ? AND c.document_id IN ({marks})"
                            f" ORDER BY bm25(doc_chunks_fts) LIMIT 100", [q, *doc_ids])):
                        lexical[r["id"]] = 1.0 / (1 + rank * 0.1)
                except sqlite3.OperationalError:
                    pass
        scored = []
        for r in rows:
            sim = cosine(qvec, self._vector(r["id"], r["embedding"]))
            score = 0.6 * sim + 0.4 * lexical.get(r["id"], 0.0) + (0.02 if r["ord"] == 0 else 0)
            scored.append((score, r))
        scored.sort(key=lambda x: x[0], reverse=True)
        chosen, total, per_doc = [], 0, {d: 0 for d in doc_ids}
        # Guarantee every document at least its best chunk, then fill by score.
        firsts = []
        for doc in doc_ids:
            best = next((item for item in scored if item[1]["document_id"] == doc), None)
            if best:
                firsts.append(best)
        for score, r in firsts + [s for s in scored if s not in firsts]:
            if any(c["id"] == r["id"] for c in chosen):
                continue
            if total + len(r["text"]) > max_chars and per_doc.get(r["document_id"], 0) >= per_doc_min:
                continue
            if total + len(r["text"]) > max_chars * 1.2:
                break
            chosen.append({"id": r["id"], "document_id": r["document_id"], "page": r["page"], "section": r["section"],
                           "kind": r["kind"], "text": r["text"], "score": round(score, 3)})
            per_doc[r["document_id"]] = per_doc.get(r["document_id"], 0) + 1
            total += len(r["text"])
        return chosen

    def doc_by_path(self, resolved: Resolved) -> Any:
        with self.db.read() as conn:
            return conn.execute("SELECT * FROM documents WHERE folder_id = ? AND rel_path = ?",
                                (resolved.folder.id, resolved.rel)).fetchone()

    def stats(self) -> dict[str, Any]:
        with self.db.read() as conn:
            docs = conn.execute("SELECT status, COUNT(*) n FROM documents GROUP BY status").fetchall()
            chunks = conn.execute("SELECT COUNT(*) FROM doc_chunks").fetchone()[0]
        return {"documents": {r["status"]: r["n"] for r in docs}, "chunks": chunks}


def iso_from_ts(ts: float | None) -> str | None:
    if ts is None:
        return None
    from datetime import datetime, timezone

    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _snippet(text: str, query: str, width: int = 240) -> str:
    lowered = text.lower()
    pos = -1
    for word in sorted((w for w in re.split(r"\W+", query.lower()) if len(w) >= 3), key=len, reverse=True):
        pos = lowered.find(word)
        if pos >= 0:
            break
    start = max(0, pos - width // 3) if pos >= 0 else 0
    snippet = " ".join(text[start:start + width].split())
    return ("…" if start > 0 else "") + snippet + ("…" if start + width < len(text) else "")


def protected(name: str) -> bool:
    return is_protected_name(name)
