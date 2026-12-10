"""0.4 research: publication dates, source checks, PDF discovery and reading, report export to PDF/DOCX with
clickable source links. The web is SIMULATED (local transport, real URL checks); real internet search is not
reachable from the build workspace.
"""

from __future__ import annotations

import io
import json
import urllib.parse
from pathlib import Path
from typing import Any

from app.web.fetch import RawResponse, check_url

from .docfixtures import make_pdf
from .v3helpers import V3, Script, call, text

ARTICLE = (
    "<html><head><title>Rust ownership explained</title>"
    "<meta property='article:published_time' content='2026-11-02T09:00:00+01:00'></head><body>"
    "<p>Rust ownership rules guarantee memory safety without a garbage collector. Every value has a single owner "
    "and the borrow checker enforces references at compile time, which prevents data races and dangling pointers.</p>"
    "<a href='/files/rust-memory-safety.pdf'>Full paper (PDF)</a></body></html>")
SECOND = (
    "<html><head><title>Memory safety in systems languages</title>"
    "<script type='application/ld+json'>{\"@type\": \"Article\", \"datePublished\": \"2025-06-15\"}</script>"
    "</head><body><p>Memory safety bugs such as use-after-free are common in C. Rust ownership and the borrow "
    "checker remove these memory safety bugs at compile time, with no garbage collector at runtime.</p></body></html>")


def _paper(tmp: Path) -> bytes:
    path = tmp / "paper.pdf"
    make_pdf(path, ["Ownership and borrowing in Rust: a formal model of memory safety.",
                    "Results: the borrow checker rejects all programs with dangling references."])
    return path.read_bytes()


def make_web(tmp: Path) -> Any:
    pdf = _paper(tmp)

    def web(url: str, headers: dict[str, str], timeout: float, max_bytes: int) -> RawResponse:
        check_url(url)
        if "api.php" in url:
            q = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)["srsearch"][0]
            hits = [{"title": "Rust ownership", "snippet": "ownership"}, {"title": "Memory safety", "snippet": "x"}] \
                if "rust" in q.lower() else []
            return RawResponse(200, {"content-type": "application/json"},
                               json.dumps({"query": {"search": hits}}).encode())
        if url.endswith("/wiki/Rust_ownership"):
            return RawResponse(200, {"content-type": "text/html"}, ARTICLE.encode())
        if url.endswith("/wiki/Memory_safety"):
            return RawResponse(200, {"content-type": "text/html", "last-modified": "Tue, 01 Dec 2026 10:00:00 GMT"},
                               SECOND.encode())
        if url.endswith("/files/rust-memory-safety.pdf"):
            return RawResponse(200, {"content-type": "application/pdf"}, pdf[:max_bytes], len(pdf) > max_bytes)
        return RawResponse(404, {"content-type": "text/html"}, b"not found")

    return web


def env_for(tmp_path: Path, provider: Any = None, **kw: Any) -> V3:
    return V3(tmp_path, provider, search_transport=make_web(tmp_path), **{"search_provider": "wikipedia", **kw})


def test_research_reports_dates_source_checks_and_reads_linked_pdfs(tmp_path: Path) -> None:
    env = env_for(tmp_path)
    result = env.hub.web.research("Rust ownership memory safety", run_id=None, request_id=None, max_sources=2,
                                  lang="en", include_pdfs=1)
    sources = result["sources"]
    assert [s["kind"] for s in sources] == ["html", "html", "pdf"]
    first, second, paper = sources
    assert first["published"] == "2026-11-02" and first["date_source"] == "meta:article:published_time"
    assert second["published"] == "2025-06-15" and second["date_source"] == "json-ld:datePublished"
    assert paper["url"].endswith("rust-memory-safety.pdf") and "[page 2]" in " ".join(paper["passages"])
    assert result["pdfs_found"] == [paper["url"]]
    check = first["verification"]
    assert check["https"] is True and check["http_ok"] is True and check["same_site_as_link"] is True
    assert check["age_days"] is not None and len(check["sha256"]) == 64
    assert result["verification"]["sources"] == 3 and result["verification"]["with_date"] >= 2
    assert "not about whether their claims are true" in result["verification"]["note"]
    assert "_text" not in json.dumps(sources)  # the raw page text never goes to the model beyond the passages


def test_fetching_a_pdf_url_returns_page_marked_text_and_is_recorded(tmp_path: Path) -> None:
    env = env_for(tmp_path)
    page = env.hub.web.fetch_page("https://en.wikipedia.org/files/rust-memory-safety.pdf", run_id=None)
    assert page["kind"] == "pdf" and page["pages"] == 2
    assert page["content"].startswith('<data source="web"') and "[page 1]" in page["content"]
    stored = env.hub.web.sources(None)
    assert stored[0]["url"].endswith(".pdf") and stored[0]["sha256"]


def test_research_report_exports_pdf_and_docx_with_clickable_sources(tmp_path: Path) -> None:
    provider = Script(
        call("research_topic", topic="Rust ownership", max_sources=2),
        call("create_research_report", path="jarvis-output/rust.pdf", format="pdf", title="Rust ownership",
             body="Ownership guarantees memory safety [1][2]."),
        call("create_research_report", path="jarvis-output/rust.docx", format="docx", title="Rust ownership",
             body="Ownership guarantees memory safety [1][2]."),
        text("Both reports are ready."))
    env = env_for(tmp_path, provider)
    reply = env.b.ok("research the topic Rust ownership online and write a PDF report with sources")
    pending = [a for a in reply["actions"] if a["status"] == "pending_approval"]
    assert len(pending) == 1  # the engine stops at the first approval
    second = env.b.decide(pending[0]["approval"]["id"]).json()["continuation"]
    docx_approval = [a for a in second["actions"] if a["status"] == "pending_approval"][0]["approval"]["id"]
    final = env.b.decide(docx_approval).json()["continuation"]
    assert final["run_state"] == "completed" and "jarvis-output/rust.pdf" in final["reply"]
    out = env.settings.data_path("output")
    from pypdf import PdfReader

    uris = [a.get_object()["/A"]["/URI"] for p in PdfReader(out / "rust.pdf").pages for a in (p.get("/Annots") or [])]
    assert "https://en.wikipedia.org/wiki/Rust_ownership" in uris
    import docx

    links = [r.target_ref for r in docx.Document(str(out / "rust.docx")).part.rels.values() if r.reltype.endswith("/hyperlink")]
    assert "https://en.wikipedia.org/wiki/Memory_safety" in links
    text_pdf = "".join(p.extract_text() for p in PdfReader(out / "rust.pdf").pages)
    assert "published 2026-11-02" in " ".join(text_pdf.split())
    report = env.run(reply["run_id"])["report"]
    assert sorted(report["artifacts"]) == ["jarvis-output/rust.docx", "jarvis-output/rust.pdf"]
    _ = io
