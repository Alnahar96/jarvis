"""Web research: search -> fetch public pages -> extract -> rank passages -> cite sources.

Every fetched page is recorded in web_sources with URL, final URL, title, HTTP status, SHA-256 and the UTC
retrieval time, so citations in reports are verifiable. Page text is untrusted data (wrapped, scanned for
injection, hidden HTML elements dropped). URLs the model wants to open must come from the owner's message,
a search result or a link on an already fetched page; anything else needs explicit approval (this blocks
the classic "send private data to attacker.example/?q=..." exfiltration through an injected page).
"""

from __future__ import annotations

import hashlib
import re
import threading
import urllib.parse
from typing import Any

from ..files.extract import html_to_text, parse_html
from ..memory.embeddings import cosine, hashing_embed
from ..tool_errors import ToolError
from ..untrusted import injection_signals, wrap
from ..util import iso
from .fetch import SafeFetcher
from .search import SearchService

TEXT_TYPES = ("text/html", "application/xhtml+xml", "text/plain", "application/json", "text/markdown")
DOWNLOAD_TYPES = {"application/pdf": ".pdf",
                  "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
                  "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx",
                  "application/vnd.openxmlformats-officedocument.presentationml.presentation": ".pptx",
                  "text/csv": ".csv", "text/plain": ".txt", "application/zip": ".zip", "application/json": ".json"}
_URL_IN_TEXT = re.compile(r"https?://[^\s<>\"')\]]+")


def urls_in(text: str) -> set[str]:
    return {u.rstrip(".,;:!?") for u in _URL_IN_TEXT.findall(text or "")}


def _norm(url: str) -> str:
    parts = urllib.parse.urlsplit(url)
    return urllib.parse.urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path or "/", parts.query, ""))


class WebResearch:
    def __init__(self, settings: Any, hub: Any, transport: Any = None) -> None:
        self.settings = settings
        self.hub = hub
        self.fetcher = SafeFetcher(settings, transport=transport)
        self.search_service = SearchService(settings, hub, self.fetcher)
        self._known: dict[str, set[str]] = {}
        self._lock = threading.Lock()

    def status(self) -> dict[str, Any]:
        return {**self.search_service.status(), "fetch": True, "private_hosts": self.settings.web_allow_private_hosts}

    # ------------------------------------------------------------------ URL provenance
    def remember(self, run_id: str | None, urls: set[str] | list[str]) -> None:
        if not run_id:
            return
        with self._lock:
            self._known.setdefault(run_id, set()).update(_norm(u) for u in urls if u.startswith(("http://", "https://")))
            if len(self._known) > 200:
                self._known.pop(next(iter(self._known)))

    def is_known(self, run_id: str | None, url: str) -> bool:
        with self._lock:
            return bool(run_id) and _norm(url) in self._known.get(run_id or "", set())

    # ------------------------------------------------------------------ operations
    def search(self, query: str, *, run_id: str | None, request_id: str | None, limit: int = 6,
               lang: str = "en") -> dict[str, Any]:
        result = self.search_service.search(query, limit=limit, lang=lang, request_id=request_id)
        self.remember(run_id, [h["url"] for h in result["hits"]])
        for hit in result["hits"]:
            if hit.get("snippet"):
                hit["snippet"] = wrap("web", hit["snippet"], ref=hit["url"])
        if result.get("grounded_answer"):
            result["grounded_answer"] = wrap("web_search_answer", result["grounded_answer"], ref="google")
        result["retrieved_at"] = iso(self.hub.clock())
        return result

    def fetch_page(self, url: str, *, run_id: str | None, max_chars: int = 6000, via: str = "fetch") -> dict[str, Any]:
        result = self.fetcher.get(url)
        ctype = result.content_type.split(";")[0].strip().lower()
        if result.status >= 400:
            self._record(run_id, url, result, title=None, text="", via=via, flagged=False)
            raise ToolError(f"http_{result.status}")
        if ctype and ctype not in TEXT_TYPES:
            raise ToolError("not_a_text_page", content_type=ctype)
        raw = result.text
        if ctype in ("text/html", "application/xhtml+xml") or raw.lstrip()[:15].lower().startswith(("<!doctype", "<html")):
            parser = parse_html(raw)
            title = " ".join(parser.title.split())[:200] or None
            text = html_to_text(parser)
            links = []
            for href, label in parser.links:
                absolute = urllib.parse.urljoin(result.final_url, href)
                if absolute.startswith(("http://", "https://")):
                    links.append({"url": absolute.split("#")[0], "text": label})
            tables = [rows for rows in parser.tables if len(rows) >= 2][:5]
        else:
            title, text, links, tables = None, raw, [], []
        signals = injection_signals(text)
        captcha = bool(re.search(r"captcha|i'?m not a robot|verify you are human|bist du ein mensch|client challenge|"
                                 r"checking your browser|enable javascript and cookies", text[:5000] + (title or ""), re.I))
        self._record(run_id, url, result, title=title, text=text, via=via, flagged=bool(signals))
        self.remember(run_id, {result.final_url, *(l["url"] for l in links[:200])})
        return {"url": url, "final_url": result.final_url, "title": title, "http_status": result.status,
                "retrieved_at": iso(self.hub.clock()), "content": wrap("web", text[:max_chars], ref=result.final_url),
                "truncated": len(text) > max_chars or result.truncated, "links": links[:25], "tables": tables,
                "injection_warning": bool(signals), "captcha_detected": captcha,
                "_text": text}

    def _record(self, run_id: str | None, url: str, result: Any, *, title: str | None, text: str, via: str,
                flagged: bool) -> None:
        with self.hub.db.transaction() as conn:
            conn.execute("INSERT INTO web_sources (run_id, url, final_url, title, retrieved_at, http_status, content_type,"
                         " sha256, excerpt, injection_flag, via) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                         (run_id, url, result.final_url, title, iso(self.hub.clock()), result.status,
                          result.content_type[:100], hashlib.sha256(result.body).hexdigest(), text[:500], int(flagged), via))

    def research(self, topic: str, *, run_id: str | None, request_id: str | None, max_sources: int, lang: str,
                 cancel: Any = None) -> dict[str, Any]:
        found = self.search(topic, run_id=run_id, request_id=request_id, limit=max_sources + 3, lang=lang)
        query_vec = hashing_embed(topic)
        sources, failures = [], []
        for hit in found["hits"]:
            if len(sources) >= max_sources:
                break
            if cancel is not None:
                cancel.raise_if_cancelled()
            try:
                page = self.fetch_page(hit["url"], run_id=run_id, via="research")
            except ToolError as exc:
                failures.append({"url": hit["url"], "error": exc.code})
                continue
            if page["captcha_detected"]:
                failures.append({"url": hit["url"], "error": "captcha_detected_not_bypassed"})
                continue
            paragraphs = [p.strip() for p in re.split(r"\n\s*\n|\n", page["_text"]) if len(p.strip()) > 80]
            scored = sorted(paragraphs, key=lambda p: cosine(query_vec, hashing_embed(p)), reverse=True)[:3]
            number = len(sources) + 1
            sources.append({"n": number, "title": page["title"] or hit["title"], "url": page["final_url"],
                            "retrieved_at": page["retrieved_at"], "injection_warning": page["injection_warning"],
                            "passages": [wrap("web", p[:700], ref=f"[{number}] {page['final_url']}") for p in scored]})
        return {"topic": topic, "search_provider": found["provider"], "sources": sources, "failed": failures,
                "grounded_answer": found.get("grounded_answer"), "search_queries": found.get("search_queries", []),
                "instruction": "Write the answer from these passages only and cite them as [n]; list the sources "
                               "with URL and retrieval time. Say clearly when the sources do not answer something."}

    def download(self, url: str, dest_virtual: str, *, run_id: str | None) -> dict[str, Any]:
        target = self.hub.guard.resolve(dest_virtual, write=True, must_exist=False)
        if target.path.exists() and target.path.is_dir():
            name = urllib.parse.unquote(urllib.parse.urlsplit(url).path.rsplit("/", 1)[-1]) or "download"
            target = self.hub.guard.resolve(f"{target.virtual}/{name}", write=True, must_exist=False)
        if target.path.exists():
            raise ToolError("target_exists")
        result = self.fetcher.get(url, max_bytes=50 * 1024 * 1024, accept="*/*")
        if result.status != 200:
            raise ToolError(f"http_{result.status}")
        if result.truncated:
            raise ToolError("download_too_large")
        ctype = result.content_type.split(";")[0].strip().lower()
        ext = DOWNLOAD_TYPES.get(ctype)
        if ext is None:
            raise ToolError("download_type_not_allowed", content_type=ctype)
        if not target.path.name.lower().endswith(ext):
            target = self.hub.guard.resolve(f"{target.virtual}{ext}", write=True, must_exist=False)
        self.hub.guard.recheck_before_write(target)
        with open(target.path, "xb") as fh:
            fh.write(result.body)
        digest = hashlib.sha256(result.body).hexdigest()
        self._record(run_id, url, result, title=target.path.name, text="", via="download", flagged=False)
        return {"saved_to": target.virtual, "bytes": len(result.body), "sha256": digest, "content_type": ctype,
                "source_url": result.final_url, "retrieved_at": iso(self.hub.clock()),
                "verified": target.path.stat().st_size == len(result.body)}

    def sources(self, run_id: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        with self.hub.db.read() as conn:
            rows = conn.execute("SELECT url, final_url, title, retrieved_at, http_status, sha256, injection_flag, via, run_id"
                                " FROM web_sources WHERE (? IS NULL OR run_id = ?) ORDER BY id DESC LIMIT ?",
                                (run_id, run_id, limit)).fetchall()
        return [dict(r) for r in rows]
