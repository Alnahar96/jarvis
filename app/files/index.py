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
import logging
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

log = logging.getLogger("jarvis.index")
from .extract import Extracted, ExtractionError, extract, extract_guarded, kind_for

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
    embedded: int = 0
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
        self.dense: Any = None          # 0.4: optional multilingual embedder (app/files/embeddings.py)
        self._dense_cache: dict[str, Any] = {}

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
            self._dense_cache.clear()
        if self.dense is not None and not report.cancelled:
            remaining = max(0.0, budget - (time.monotonic() - started))
            report.embedded = self.embed_pending(time_budget_s=min(remaining, budget), cancel=cancel)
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
                extracted = extract_guarded(path, settings=self.settings, ocr=self.ocr, token=cancel)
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

    RRF_K = 60
    _WEIGHTS = {"name": 1.0, "extension": 1.0, "content": 1.0, "semantic": 0.7, "meaning": 1.1}

    def search(self, query: str, *, folder_ids: list[int] | None = None, exts: list[str] | None = None,
               mode: str = "auto", limit: int = 10, doc_ids: list[int] | None = None,
               variants: list[str] | None = None, only: frozenset[str] | None = None) -> list[dict[str, Any]]:
        """Hybrid search: file names, keywords (FTS5/BM25), local hashing similarity and - if enabled - multilingual
        dense embeddings, fused with Reciprocal Rank Fusion. `variants` are the same query in other languages
        (written by the model) for cross-language retrieval."""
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
        queries: list[str] = []
        for q in [query, *(variants or [])][:4]:
            if q and q.strip() and q.strip() not in queries:
                queries.append(q.strip()[:300])
        rankings: list[tuple[str, bool, list[tuple[int, Any]]]] = []  # (kind, from a variant, ranked hits)
        filters = [*allowed, *ext_params, *doc_params]

        with self.db.read() as conn:
            if mode in ("auto", "name"):
                for qi, q in enumerate(queries):
                    words = [w for w in re.split(r"[\s_\-./]+", q.lower()) if len(w) >= 2][:6] or [q.lower()]
                    like = " AND ".join("lower(d.rel_path) LIKE ?" for _ in words)
                    rows = conn.execute(
                        f"SELECT d.id FROM documents d WHERE d.folder_id IN ({marks}){ext_sql}{doc_sql} AND {like}"
                        f" LIMIT 200", [*filters, *[f"%{w}%" for w in words]]).fetchall()
                    rankings.append(("name", qi > 0, [(r["id"], None) for r in rows]))
            if mode == "name" and not query.strip() and exts:
                rows = conn.execute(f"SELECT d.id FROM documents d WHERE d.folder_id IN ({marks}){ext_sql} LIMIT 200",
                                    [*allowed, *ext_params]).fetchall()
                rankings.append(("extension", False, [(r["id"], None) for r in rows]))
            if mode in ("auto", "content", "semantic") and queries:
                has_fts = conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'doc_chunks_fts'").fetchone()
                if has_fts and mode != "semantic":
                    for qi, q in enumerate(queries):
                        fq = fts_query(q)
                        if not fq:
                            continue
                        try:
                            rows = conn.execute(
                                f"SELECT c.id, c.document_id, c.page, c.section, c.text FROM doc_chunks_fts f"
                                f" JOIN doc_chunks c ON c.id = f.rowid JOIN documents d ON d.id = c.document_id"
                                f" WHERE doc_chunks_fts MATCH ? AND d.folder_id IN ({marks}){ext_sql}{doc_sql}"
                                f" ORDER BY bm25(doc_chunks_fts) LIMIT 300", [fq, *filters]).fetchall()
                        except sqlite3.OperationalError:
                            rows = []
                        rankings.append(("content", qi > 0, [(r["document_id"], r) for r in rows]))
                chunk_rows = conn.execute(
                    f"SELECT c.id, c.document_id, c.page, c.section, c.text, c.embedding FROM doc_chunks c"
                    f" JOIN documents d ON d.id = c.document_id WHERE d.folder_id IN ({marks}){ext_sql}{doc_sql}"
                    f" LIMIT 60000", filters).fetchall()
                for qi, q in enumerate(queries):
                    qvec = hashing_embed(q)
                    best = [(sim, r) for r in chunk_rows
                            if (sim := cosine(qvec, self._vector(r["id"], r["embedding"]))) >= 0.12]
                    best.sort(key=lambda x: x[0], reverse=True)
                    rankings.append(("semantic", qi > 0, [(r["document_id"], r) for _, r in best[:300]]))
                if self.dense is not None:
                    for qi, ranked in enumerate(self._dense_rank(conn, queries, marks, ext_sql, doc_sql, filters)):
                        rankings.append(("meaning", qi > 0, ranked))
            if only is not None:  # 0.5 benchmark: evaluate one retrieval method on its own
                rankings = [r for r in rankings if r[0] in only]
            scores: dict[int, dict[str, Any]] = {}
            for kind, from_variant, ranked in rankings:
                rank = 0
                seen: set[int] = set()
                for doc_id, chunk in ranked:
                    if doc_id in seen:
                        continue
                    seen.add(doc_id)
                    entry = scores.setdefault(doc_id, {"score": 0.0, "how": set(), "chunk": None, "chunk_rank": 1e9})
                    entry["score"] += self._WEIGHTS[kind] / (self.RRF_K + rank)
                    entry["how"].add(kind)
                    if from_variant:
                        entry["how"].add("cross_language")
                    if chunk is not None and rank < entry["chunk_rank"]:
                        entry["chunk"], entry["chunk_rank"] = chunk, rank
                    rank += 1
            if not scores:
                return []
            ids = list(scores)
            docs = {r["id"]: r for r in conn.execute(
                f"SELECT * FROM documents WHERE id IN ({','.join('?' * len(ids))})", ids)}
        top = max(entry["score"] for entry in scores.values()) or 1.0
        ranked_docs = sorted(scores.items(), key=lambda kv: kv[1]["score"], reverse=True)[:limit]
        hits = []
        for doc_id, info in ranked_docs:
            row = docs.get(doc_id)
            if row is None:
                continue
            folder = folders[row["folder_id"]]
            chunk = info["chunk"]
            hits.append({
                "path": f"{folder.label}/{row['rel_path']}", "name": row["name"], "kind": row["kind"],
                "score": round(info["score"] / top, 3), "match": sorted(info["how"]), "title": row["title"],
                "page": chunk["page"] if chunk is not None else None,
                "section": chunk["section"] if chunk is not None else None,
                "snippet": _snippet(chunk["text"], query) if chunk is not None else None,
                "size": row["size"], "modified": iso_from_ts(row["mtime"]), "status": row["status"],
                "external_ai": folder.external_ai,
            })
        return hits

    # ------------------------------------------------------------------ 0.4: dense multilingual vectors
    def _dense_matrix(self, conn: Any) -> tuple[list[int], list[int], Any]:
        """(chunk ids, document ids, vectors) of the active dense model, cached until the index changes."""
        name = self.dense.name
        with self._lock:
            cached = self._dense_cache.get(name)
        if cached is not None:
            return cached
        rows = conn.execute("SELECT v.chunk_id, c.document_id, v.vector FROM doc_vectors v JOIN doc_chunks c ON"
                            " c.id = v.chunk_id WHERE v.model = ?", (name,)).fetchall()
        chunk_ids = [r["chunk_id"] for r in rows]
        doc_ids = [r["document_id"] for r in rows]
        try:
            import numpy as np

            matrix: Any = np.vstack([np.frombuffer(r["vector"], dtype=np.float32) for r in rows]) if rows else None
        except ImportError:
            from .embeddings import unpack

            matrix = [unpack(r["vector"]) for r in rows]
        result = (chunk_ids, doc_ids, matrix)
        with self._lock:
            self._dense_cache[name] = result
        return result

    def _dense_scores(self, conn: Any, queries: list[str]) -> list[dict[int, float]]:
        """Per query: chunk id -> cosine similarity (only chunks of the active model)."""
        from .embeddings import normalize, similarity

        chunk_ids, _, matrix = self._dense_matrix(conn)
        if not chunk_ids:
            return [{} for _ in queries]
        try:
            qvecs = [normalize(v) for v in self.dense.embed(queries)]
        except Exception as exc:  # noqa: BLE001 - model missing / download failed: keyword search still works
            self.dense.error = type(exc).__name__
            log.warning("dense embeddings unavailable: %s", type(exc).__name__)
            return [{} for _ in queries]
        out = []
        for qv in qvecs:
            try:
                import numpy as np

                sims = matrix @ np.asarray(qv, dtype=np.float32)
                out.append({cid: float(sim) for cid, sim in zip(chunk_ids, sims)})
            except ImportError:
                out.append({cid: similarity(vec, qv) for cid, vec in zip(chunk_ids, matrix)})
        return out

    def _dense_rank(self, conn: Any, queries: list[str], marks: str, ext_sql: str, doc_sql: str,
                    filters: list[Any]) -> list[list[tuple[int, Any]]]:
        per_query = self._dense_scores(conn, queries)
        rows = {r["id"]: r for r in conn.execute(
            f"SELECT c.id, c.document_id, c.page, c.section, c.text FROM doc_chunks c JOIN documents d ON"
            f" d.id = c.document_id JOIN doc_vectors v ON v.chunk_id = c.id WHERE d.folder_id IN ({marks})"
            f"{ext_sql}{doc_sql}", filters)}
        ranked_lists = []
        for sims in per_query:
            best = sorted(((sim, cid) for cid, sim in sims.items() if cid in rows and sim >= 0.3), reverse=True)
            ranked_lists.append([(rows[cid]["document_id"], rows[cid]) for _, cid in best[:200]])
        return ranked_lists

    def embed_pending(self, *, time_budget_s: float = 30.0, batch: int = 32, cancel: Any = None) -> int:
        """Compute dense vectors for chunks that have none yet (or one of another model). Returns how many."""
        if self.dense is None:
            return 0
        from .embeddings import pack

        name = self.dense.name
        started, done = time.monotonic(), 0
        while time.monotonic() - started < time_budget_s:
            if cancel is not None and cancel.cancelled:
                break
            with self.db.read() as conn:
                rows = conn.execute("SELECT c.id, c.text FROM doc_chunks c LEFT JOIN doc_vectors v ON v.chunk_id = c.id"
                                    " AND v.model = ? WHERE v.chunk_id IS NULL ORDER BY c.id LIMIT ?",
                                    (name, batch)).fetchall()
            if not rows:
                break
            try:
                vectors = self.dense.embed([r["text"] for r in rows])
            except Exception as exc:  # noqa: BLE001
                self.dense.error = type(exc).__name__
                log.warning("embedding failed: %s", type(exc).__name__)
                break
            with self.db.transaction() as conn:
                conn.executemany("INSERT OR REPLACE INTO doc_vectors (chunk_id, model, vector) VALUES (?, ?, ?)",
                                 [(r["id"], name, pack(v)) for r, v in zip(rows, vectors)])
            done += len(rows)
        if done:
            with self._lock:
                self._dense_cache.clear()
        return done

    def relevant_chunks(self, doc_ids: list[int], query: str, *, max_chars: int, per_doc_min: int = 1,
                        variants: list[str] | None = None) -> list[dict[str, Any]]:
        """Top chunks for a question across documents, within a character budget (never whole documents)."""
        queries = [q for q in [query, *(variants or [])][:4] if q and q.strip()]
        qvecs = [hashing_embed(q) for q in queries]
        with self.db.read() as conn:
            marks = ",".join("?" * len(doc_ids))
            rows = conn.execute(f"SELECT id, document_id, ord, page, section, kind, text, embedding FROM doc_chunks"
                                f" WHERE document_id IN ({marks})", doc_ids).fetchall()
            lexical: dict[int, float] = {}
            if conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'doc_chunks_fts'").fetchone():
                for q in queries:
                    fq = fts_query(q)
                    if not fq:
                        continue
                    try:
                        for rank, r in enumerate(conn.execute(
                                f"SELECT c.id FROM doc_chunks_fts f JOIN doc_chunks c ON c.id = f.rowid"
                                f" WHERE doc_chunks_fts MATCH ? AND c.document_id IN ({marks})"
                                f" ORDER BY bm25(doc_chunks_fts) LIMIT 100", [fq, *doc_ids])):
                            lexical[r["id"]] = max(lexical.get(r["id"], 0.0), 1.0 / (1 + rank * 0.1))
                    except sqlite3.OperationalError:
                        pass
            dense: dict[int, float] = {}
            if self.dense is not None:
                for sims in self._dense_scores(conn, queries):
                    for cid, sim in sims.items():
                        dense[cid] = max(dense.get(cid, 0.0), sim)
        scored = []
        for r in rows:
            sim = max((cosine(qv, self._vector(r["id"], r["embedding"])) for qv in qvecs), default=0.0)
            if dense:
                score = 0.25 * sim + 0.45 * max(0.0, dense.get(r["id"], 0.0)) + 0.3 * lexical.get(r["id"], 0.0)
            else:
                score = 0.6 * sim + 0.4 * lexical.get(r["id"], 0.0)
            scored.append((score + (0.02 if r["ord"] == 0 else 0), r))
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
