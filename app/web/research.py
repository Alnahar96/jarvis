"""Web research: search -> fetch public pages -> extract -> rank passages -> cite sources.

Every fetched page is recorded in web_sources with URL, final URL, title, HTTP status, SHA-256 and the UTC
retrieval time, so citations in reports are verifiable. Page text is untrusted data (wrapped, scanned for
injection, hidden HTML elements dropped). URLs the model wants to open must come from the owner's message,
a search result or a link on an already fetched page; anything else needs explicit approval (this blocks
the classic "send private data to attacker.example/?q=..." exfiltration through an injected page).
"""

from __future__ import annotations

import hashlib
import io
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
from .meta import header_modified, html_dates, pdf_date, verify_sources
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
        self.fetcher.privacy = getattr(hub, "privacy", None)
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
        if ctype == "application/pdf" and result.truncated:  # 0.4: public PDFs get a larger (still bounded) limit
            result = self.fetcher.get(url, max_bytes=self.settings.web_max_pdf_mb * 1024 * 1024,
                                      accept="application/pdf,*/*;q=0.5")
        if result.status >= 400:
            self._record(run_id, url, result, title=None, text="", via=via, flagged=False)
            raise ToolError(f"http_{result.status}")
        if ctype == "application/pdf" or result.body[:5] == b"%PDF-":
            return self._pdf_page(url, result, run_id=run_id, max_chars=max_chars, via=via)
        if ctype and ctype not in TEXT_TYPES:
            raise ToolError("not_a_text_page", content_type=ctype)
        raw = result.text
        dates: dict[str, Any] = {"published": None, "modified": None, "date_source": None}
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
            dates = html_dates(raw)
        else:
            title, text, links, tables = None, raw, [], []
        if dates["modified"] is None:
            dates["modified"] = header_modified(result.headers)
            if dates["published"] is None and dates["modified"]:
                dates["date_source"] = "http:last-modified"
        signals = injection_signals(text)
        captcha = bool(re.search(r"captcha|i'?m not a robot|verify you are human|bist du ein mensch|client challenge|"
                                 r"checking your browser|enable javascript and cookies", text[:5000] + (title or ""), re.I))
        self._record(run_id, url, result, title=title, text=text, via=via, flagged=bool(signals),
                     published=dates["published"] or dates["modified"])
        self.remember(run_id, {result.final_url, *(l["url"] for l in links[:200])})
        pdfs = []
        for link in links:
            path = urllib.parse.urlsplit(link["url"]).path.lower()
            if path.endswith(".pdf") and link["url"] not in [p["url"] for p in pdfs]:
                pdfs.append({"url": link["url"], "text": (link.get("text") or "")[:120]})
        return {"url": url, "final_url": result.final_url, "title": title, "http_status": result.status,
                "retrieved_at": iso(self.hub.clock()), "content": wrap("web", text[:max_chars], ref=result.final_url),
                "truncated": len(text) > max_chars or result.truncated, "links": links[:25], "tables": tables,
                "pdf_links": pdfs[:10], "published": dates["published"], "modified": dates["modified"],
                "date_source": dates["date_source"], "sha256": hashlib.sha256(result.body).hexdigest(),
                "injection_warning": bool(signals), "captcha_detected": captcha,
                "_text": text}

    def _pdf_page(self, url: str, result: Any, *, run_id: str | None, max_chars: int, via: str) -> dict[str, Any]:
        """Text of a public PDF with page markers (read in memory; nothing is saved)."""
        if result.truncated:
            raise ToolError("pdf_too_large")
        try:
            from pypdf import PdfReader

            reader = PdfReader(io.BytesIO(result.body))
            if reader.is_encrypted:
                raise ToolError("encrypted")
            pages = []
            for number, page in enumerate(reader.pages[:80], start=1):
                pages.append((number, (page.extract_text() or "").strip()))
            meta = {k: str(v) for k, v in (reader.metadata or {}).items()}
        except ToolError:
            raise
        except Exception:  # noqa: BLE001 - malformed PDF from the web
            raise ToolError("unreadable_pdf") from None
        text = "\n\n".join(f"[page {n}] {t}" for n, t in pages if t)
        title = (meta.get("/Title") or "").strip()[:200] or urllib.parse.unquote(url.rsplit("/", 1)[-1])[:200]
        published = pdf_date(meta)
        signals = injection_signals(text)
        self._record(run_id, url, result, title=title, text=text, via=via, flagged=bool(signals), published=published)
        return {"url": url, "final_url": result.final_url, "title": title, "http_status": result.status,
                "retrieved_at": iso(self.hub.clock()), "content": wrap("web", text[:max_chars], ref=result.final_url),
                "truncated": len(text) > max_chars, "links": [], "tables": [], "pdf_links": [], "pages": len(pages),
                "kind": "pdf", "published": published, "modified": None,
                "date_source": "pdf:metadata" if published else None,
                "sha256": hashlib.sha256(result.body).hexdigest(), "injection_warning": bool(signals),
                "captcha_detected": False, "_text": text}

    def _record(self, run_id: str | None, url: str, result: Any, *, title: str | None, text: str, via: str,
                flagged: bool, published: str | None = None) -> None:
        with self.hub.db.transaction() as conn:
            conn.execute("INSERT INTO web_sources (run_id, url, final_url, title, retrieved_at, http_status, content_type,"
                         " sha256, excerpt, injection_flag, via, published_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                         (run_id, url, result.final_url, title, iso(self.hub.clock()), result.status,
                          result.content_type[:100], hashlib.sha256(result.body).hexdigest(), text[:500], int(flagged), via,
                          published))

    def research(self, topic: str, *, run_id: str | None, request_id: str | None, max_sources: int, lang: str,
                 cancel: Any = None, include_pdfs: int = 0) -> dict[str, Any]:
        found = self.search(topic, run_id=run_id, request_id=request_id, limit=max_sources + 3, lang=lang)
        query_vec = hashing_embed(topic)
        sources, failures, pdf_candidates = [], [], []

        def add(page: dict[str, Any], requested: str, fallback_title: str | None) -> None:
            paragraphs = [p.strip() for p in re.split(r"\n\s*\n|\n", page["_text"]) if len(p.strip()) > 80]
            scored = sorted(paragraphs, key=lambda p: cosine(query_vec, hashing_embed(p)), reverse=True)[:3]
            number = len(sources) + 1
            sources.append({"n": number, "title": page["title"] or fallback_title, "url": page["final_url"],
                            "requested_url": requested, "kind": page.get("kind", "html"),
                            "retrieved_at": page["retrieved_at"], "published": page.get("published"),
                            "modified": page.get("modified"), "date_source": page.get("date_source"),
                            "http_status": page["http_status"], "sha256": page.get("sha256"),
                            "injection_warning": page["injection_warning"], "_text": page["_text"],
                            "passages": [wrap("web", p[:700], ref=f"[{number}] {page['final_url']}") for p in scored]})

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
            add(page, hit["url"], hit.get("title"))
            pdf_candidates.extend(p["url"] for p in page.get("pdf_links", []))
        # 0.4: PDF discovery - public PDFs linked from the sources (read in memory, cited with page numbers)
        pdfs_read = 0
        for pdf_url in dict.fromkeys(pdf_candidates):
            if pdfs_read >= include_pdfs:
                break
            if cancel is not None:
                cancel.raise_if_cancelled()
            try:
                page = self.fetch_page(pdf_url, run_id=run_id, via="research")
            except ToolError as exc:
                failures.append({"url": pdf_url, "error": exc.code})
                continue
            pdfs_read += 1
            add(page, pdf_url, None)
        verification = verify_sources(sources, self.hub.clock())
        self._store_verification(run_id, sources)
        for source in sources:
            source.pop("_text", None)
        return {"topic": topic, "search_provider": found["provider"], "sources": sources, "failed": failures,
                "verification": verification, "pdfs_found": list(dict.fromkeys(pdf_candidates))[:10],
                "grounded_answer": found.get("grounded_answer"), "search_queries": found.get("search_queries", []),
                "instruction": "Write the answer from these passages only and cite them as [n]; list the sources "
                               "with URL, publication date (if known) and retrieval time. Say clearly when the "
                               "sources do not answer something or disagree."}

    def _store_verification(self, run_id: str | None, sources: list[dict[str, Any]]) -> None:
        import json

        with self.hub.db.transaction() as conn:
            for s in sources:
                conn.execute("UPDATE web_sources SET verification_json = ? WHERE id = (SELECT id FROM web_sources"
                             " WHERE sha256 = ? AND (run_id = ? OR (run_id IS NULL AND ? IS NULL))"
                             " ORDER BY id DESC LIMIT 1)",
                             (json.dumps(s.get("verification"), ensure_ascii=False), s.get("sha256"), run_id, run_id))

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
        from ..execution import write_new_file

        digest = write_new_file(target.path, target.virtual, result.body, kind="download")
        self._record(run_id, url, result, title=target.path.name, text="", via="download", flagged=False)
        return {"saved_to": target.virtual, "bytes": len(result.body), "sha256": digest, "content_type": ctype,
                "source_url": result.final_url, "retrieved_at": iso(self.hub.clock()),
                "verified": target.path.stat().st_size == len(result.body)}

    def sources(self, run_id: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        with self.hub.db.read() as conn:
            rows = conn.execute("SELECT url, final_url, title, retrieved_at, http_status, sha256, injection_flag, via, run_id,"
                                " published_at, verification_json FROM web_sources WHERE (? IS NULL OR run_id = ?)"
                                " ORDER BY id DESC LIMIT ?", (run_id, run_id, limit)).fetchall()
        import json

        out = []
        for r in rows:
            item = dict(r)
            raw = item.pop("verification_json", None)
            item["verification"] = json.loads(raw) if raw else None
            out.append(item)
        return out
