"""Internet research and controlled browser tools (0.3)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import ConfigDict, Field

from ..policy import Permission
from ..tool_errors import ToolError
from ..util import iso
from .common import VirtualPath, hub, make
from .file_tools import _write_new
from .registry import ToolArgs, ToolContext, ToolSpec

BR, BW, NET, FW = "BROWSER_READ", "BROWSER_WRITE", "NETWORK_ACCESS", "FILE_WRITE"


def _sum(text: dict[str, str], *fields: str) -> Any:
    def summarize(ctx: ToolContext, args: Any, lang: str) -> str:
        values = {f: str(getattr(args, f, "") or "") for f in fields}
        return text.get(lang, text["en"]).format(**values)
    return summarize


def _url_guard(args: Any, turn: Any) -> tuple[str, str] | None:
    """Indirect prompt-injection defence: a URL the model wants to open must come from the owner's message, a
    search result or a link on a page fetched in this run. Anything else needs the owner's approval."""
    url = getattr(args, "url", "")
    if url in turn.trusted_urls:
        return None
    services = turn.services
    if services is not None and services.web is not None and services.web.is_known(turn.run_id, url):
        return None
    return ("confirm", "unverified_url")


class SearchArgs(ToolArgs):
    query: str = Field(min_length=2, max_length=300)
    limit: int = Field(default=6, ge=1, le=10)
    language: Literal["en", "de", "ar"] = "en"


def web_search(ctx: ToolContext, args: SearchArgs) -> dict[str, Any]:
    return hub(ctx).web.search(args.query, run_id=ctx.run_id, request_id=ctx.request_id, limit=args.limit,
                               lang=args.language)


class FetchArgs(ToolArgs):
    url: str = Field(min_length=8, max_length=2048)
    max_chars: int = Field(default=6000, ge=500, le=20000)


def fetch_page(ctx: ToolContext, args: FetchArgs) -> dict[str, Any]:
    page = hub(ctx).web.fetch_page(args.url, run_id=ctx.run_id, max_chars=args.max_chars)
    page.pop("_text", None)
    return page


class ResearchArgs(ToolArgs):
    topic: str = Field(min_length=3, max_length=300)
    max_sources: int = Field(default=4, ge=1, le=8)
    language: Literal["en", "de", "ar"] = "en"
    include_pdfs: int = Field(default=0, ge=0, le=3, description="Also read up to N public PDFs linked from the sources")


def research_topic(ctx: ToolContext, args: ResearchArgs) -> dict[str, Any]:
    h = hub(ctx)
    return h.web.research(args.topic, run_id=ctx.run_id, request_id=ctx.request_id,
                          max_sources=min(args.max_sources, ctx.settings.web_max_sources), lang=args.language,
                          cancel=ctx.cancel, include_pdfs=args.include_pdfs)


class DownloadArgs(ToolArgs):
    url: str = Field(min_length=8, max_length=2048)
    target: str = VirtualPath


def download_file(ctx: ToolContext, args: DownloadArgs) -> dict[str, Any]:
    return hub(ctx).web.download(args.url, args.target, run_id=ctx.run_id)


class ReportArgs(ToolArgs):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=False)  # keep exact text
    path: str = VirtualPath
    format: Literal["pdf", "docx", "md"] = "md"
    title: str = Field(min_length=3, max_length=200)
    body: str = Field(min_length=20, max_length=60000, description="Report text in Markdown with [n] citations")


def create_research_report(ctx: ToolContext, args: ReportArgs) -> dict[str, Any]:
    """Writes the report and appends the verifiable source list (URL + retrieval time) recorded in this run."""
    from ..files import generate

    h = hub(ctx)
    sources = [s for s in h.web.sources(ctx.run_id, limit=30) if s["via"] in ("research", "fetch")] if ctx.run_id else []
    if not sources:
        raise ToolError("no_sources_recorded_in_this_task")
    seen, lines = set(), ["", "## Sources"]
    for source in reversed(sources):
        url = source["final_url"] or source["url"]
        if url in seen:
            continue
        seen.add(url)
        date = f"published {source['published_at']}, " if source.get("published_at") else ""
        lines.append(f"- [{len(seen)}] {source['title'] or url} - {url} ({date}retrieved {source['retrieved_at']}, "
                     f"HTTP {source['http_status']}, sha256 {str(source['sha256'])[:12]})")
    lines += ["", "_Source checks cover retrieval (HTTPS, status, date, content hash), not the truth of claims._"]
    data = generate.render(args.format, args.title, args.body + "\n" + "\n".join(lines), None)
    result = _write_new(ctx, args.path, args.format, data)
    result["sources"] = len(seen)
    return result


class BrowserOpenArgs(ToolArgs):
    url: str = Field(min_length=8, max_length=2048)


def browser_open(ctx: ToolContext, args: BrowserOpenArgs) -> dict[str, Any]:
    h = hub(ctx)
    page = h.browser.open(args.url)
    h.web.remember(ctx.run_id, page.pop("_links", []) + [page["url"]])
    return page


class NoArgs(ToolArgs):
    pass


def browser_read(ctx: ToolContext, args: NoArgs) -> dict[str, Any]:
    h = hub(ctx)
    page = h.browser.read()
    h.web.remember(ctx.run_id, page.pop("_links", []))
    return page


class FillArgs(ToolArgs):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=False)  # keep exact text
    field: str = Field(min_length=1, max_length=120, description="field index, name, id, label or placeholder")
    value: str = Field(max_length=2000)


def browser_fill(ctx: ToolContext, args: FillArgs) -> dict[str, Any]:
    return hub(ctx).browser.fill(args.field, args.value)


class ClickArgs(ToolArgs):
    field: str = Field(min_length=1, max_length=120)


def browser_click(ctx: ToolContext, args: ClickArgs) -> dict[str, Any]:
    h = hub(ctx)
    result = h.browser.click(args.field)
    h.web.remember(ctx.run_id, [result["url_after"]])
    return result


class SubmitArgs(ToolArgs):
    form_index: int = Field(ge=0, le=50)


def browser_submit(ctx: ToolContext, args: SubmitArgs) -> dict[str, Any]:
    return hub(ctx).browser.submit(args.form_index)


def specs() -> list[ToolSpec]:
    I, C = Permission.ALLOW_WITH_INTENT, Permission.CONFIRM
    return [
        make("web_search", "Search the internet with the configured documented search service; returns titles, URLs, "
             "snippets (untrusted).", SearchArgs, web_search, scopes=(NET,), timeout_s=60, category="web",
             summarize=_sum({"en": "Search the web: {query}", "de": "Im Web suchen: {query}", "ar": "البحث في الويب: {query}"},
                            "query")),
        make("fetch_page", "Read a public web page (text, links, tables) without JavaScript. Records URL + retrieval "
             "time for citations.", FetchArgs, fetch_page, scopes=(NET, BR), guard=_url_guard, timeout_s=40,
             category="web", summarize=_sum({"en": "Open web page {url}", "de": "Webseite {url} öffnen",
                                             "ar": "فتح صفحة الويب {url}"}, "url")),
        make("research_topic", "Research a topic: search, read the best sources, return cited passages [n] with URLs "
             "and retrieval times.", ResearchArgs, research_topic, scopes=(NET, BR), timeout_s=180, category="web",
             summarize=_sum({"en": "Research: {topic}", "de": "Recherche: {topic}", "ar": "بحث: {topic}"}, "topic")),
        make("download_file", "Download a public document (PDF/DOCX/XLSX/PPTX/CSV/TXT/ZIP/JSON) into an authorized "
             "folder.", DownloadArgs, download_file, permission=I, mutating=True, scopes=(NET, FW), guard=_url_guard,
             timeout_s=120, category="web",
             summarize=_sum({"en": "Download {url} to {target}", "de": "{url} nach {target} herunterladen",
                             "ar": "تنزيل {url} إلى {target}"}, "url", "target")),
        make("create_research_report", "Write a research report (Markdown body with [n] citations); the verified "
             "source list of this task is appended automatically.", ReportArgs, create_research_report, permission=I,
             mutating=True, scopes=(FW,), timeout_s=60, category="web",
             summarize=_sum({"en": "Write research report {path}", "de": "Recherchebericht {path} schreiben",
                             "ar": "كتابة تقرير البحث {path}"}, "path")),
        make("browser_open", "Open a page in JARVIS's controlled browser (separate profile) and read it, including "
             "form fields.", BrowserOpenArgs, browser_open, scopes=(BR, NET), guard=_url_guard, automation=True,
             timeout_s=60, category="browser",
             summarize=_sum({"en": "Open {url} in the JARVIS browser", "de": "{url} im JARVIS-Browser öffnen",
                             "ar": "فتح {url} في متصفح JARVIS"}, "url")),
        make("browser_read", "Read the current page of the controlled browser again.", NoArgs, browser_read,
             scopes=(BR,), automation=True, timeout_s=30, category="browser",
             summarize=_sum({"en": "Read the current browser page", "de": "Aktuelle Browserseite lesen",
                             "ar": "قراءة صفحة المتصفح الحالية"})),
        make("browser_fill", "Type a value into a form field (never passwords, card numbers or codes).", FillArgs,
             browser_fill, permission=I, mutating=True, scopes=(BW,), automation=True, timeout_s=30, category="browser",
             summarize=_sum({"en": "Fill field '{field}' with: {value}", "de": "Feld '{field}' ausfüllen mit: {value}",
                             "ar": "ملء الحقل '{field}' بـ: {value}"}, "field", "value")),
        make("browser_click", "Click a link/button on the page (submit buttons need browser_submit).", ClickArgs,
             browser_click, permission=I, mutating=True, scopes=(BW,), automation=True, timeout_s=30, category="browser",
             summarize=_sum({"en": "Click '{field}' in the browser", "de": "'{field}' im Browser anklicken",
                             "ar": "النقر على '{field}' في المتصفح"}, "field")),
        make("browser_submit", "Submit a form (always asks; never automatic).", SubmitArgs, browser_submit,
             permission=C, mutating=True, scopes=(BW,), automation=True, timeout_s=40, category="browser",
             summarize=_sum({"en": "SUBMIT form #{form_index} on the current page", "de": "Formular #{form_index} ABSENDEN",
                             "ar": "إرسال النموذج رقم {form_index}"}, "form_index")),
    ]


def now_iso(ctx: ToolContext) -> str:
    return iso(ctx.clock())
