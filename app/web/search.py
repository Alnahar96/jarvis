"""Documented search services (no scraping of search-engine result pages).

- wikipedia: MediaWiki Action API (free, no key) - encyclopedic topics in en/de/ar.
- gemini: Grounding with Google Search through the Gemini API. Free tier: Gemini 2.5 Flash / Flash-Lite up to
  500 requests/day; NOT available for Gemini 3.x on the free tier (pricing page checked 2026-12-10).
  The search query goes to Google; free-tier content may be used to improve Google's products.
- brave: Brave Search API - no free plan any more (monthly credits require a card), therefore billable and
  refused unless JARVIS_ALLOW_PAID_USAGE=true.
- searxng: a SearXNG instance the owner runs (JSON API).
"""

from __future__ import annotations

import asyncio
import html
import re
import urllib.parse
from dataclasses import dataclass
from typing import Any

from ..tool_errors import ToolError
from .fetch import SafeFetcher


@dataclass
class SearchHit:
    title: str
    url: str
    snippet: str = ""
    source: str = ""

    def public(self) -> dict[str, str]:
        return {"title": self.title, "url": self.url, "snippet": self.snippet, "source": self.source}


def _strip_tags(text: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", text or "")).strip()


class SearchService:
    def __init__(self, settings: Any, hub: Any, fetcher: SafeFetcher) -> None:
        self.settings = settings
        self.hub = hub
        self.fetcher = fetcher

    @property
    def provider(self) -> str:
        return self.settings.search_provider

    def status(self) -> dict[str, Any]:
        name = self.provider
        info: dict[str, Any] = {"provider": name, "billable": name == "brave", "available": True, "reason": None}
        if name == "none":
            info.update(available=False, reason="no search service configured (JARVIS_SEARCH_PROVIDER)")
        elif name == "gemini":
            key = self.settings.api_key("gemini")
            info["model"] = self.settings.search_gemini_model
            if not key:
                info.update(available=False, reason="needs JARVIS_GEMINI_API_KEY")
            elif self.settings.search_gemini_model.startswith("gemini-3") and self.settings.gemini_tier == "free":
                info.update(available=False, reason="Gemini 3 grounding is not available on the free tier")
            info["data_notice"] = "Search queries are sent to Google (free tier: may be used to improve Google products)."
        elif name == "brave":
            if not self.settings.brave_api_key:
                info.update(available=False, reason="needs JARVIS_BRAVE_API_KEY")
            elif not self.settings.allow_paid_usage:
                info.update(available=False, reason="Brave Search is billable; paid usage is disabled")
        elif name == "searxng" and not self.settings.searxng_url:
            info.update(available=False, reason="needs JARVIS_SEARXNG_URL")
        return info

    def search(self, query: str, *, limit: int = 6, lang: str = "en", request_id: str | None = None) -> dict[str, Any]:
        from ..privacy import require

        require(getattr(self.hub, "privacy", None), "web")  # 0.6: even a local SearXNG forwards queries outside
        status = self.status()
        if not status["available"]:
            raise ToolError("search_unavailable", reason=status["reason"])
        query = query.strip()[:300]
        if not query:
            raise ToolError("empty_query")
        if self.provider == "wikipedia":
            return {"provider": "wikipedia", "hits": [h.public() for h in self._wikipedia(query, limit, lang)]}
        if self.provider == "searxng":
            return {"provider": "searxng", "hits": [h.public() for h in self._searxng(query, limit)]}
        if self.provider == "brave":
            self._reserve(billable=True, request_id=request_id, provider="brave")
            return {"provider": "brave", "hits": [h.public() for h in self._brave(query, limit)]}
        return self._gemini(query, request_id)

    # ------------------------------------------------------------------ providers
    def _wikipedia(self, query: str, limit: int, lang: str) -> list[SearchHit]:
        lang = lang if lang in ("en", "de", "ar") else "en"
        params = urllib.parse.urlencode({"action": "query", "list": "search", "srsearch": query, "format": "json",
                                         "srlimit": max(1, min(limit, 10)), "utf8": 1})
        data = self.fetcher.get_json(f"https://{lang}.wikipedia.org/w/api.php?{params}")
        hits = []
        for item in (data.get("query") or {}).get("search", []):
            title = str(item.get("title", ""))
            url = f"https://{lang}.wikipedia.org/wiki/" + urllib.parse.quote(title.replace(" ", "_"))
            hits.append(SearchHit(title, url, _strip_tags(str(item.get("snippet", "")))[:300], "wikipedia"))
        return hits

    def _searxng(self, query: str, limit: int) -> list[SearchHit]:
        base = (self.settings.searxng_url or "").rstrip("/")
        data = self.fetcher.get_json(f"{base}/search?" + urllib.parse.urlencode({"q": query, "format": "json"}))
        return [SearchHit(str(r.get("title", ""))[:200], str(r.get("url", "")), str(r.get("content", ""))[:300], "searxng")
                for r in (data.get("results") or [])[:limit] if r.get("url")]

    def _brave(self, query: str, limit: int) -> list[SearchHit]:
        key = self.settings.brave_api_key.get_secret_value() if self.settings.brave_api_key else ""
        data = self.fetcher.get_json("https://api.search.brave.com/res/v1/web/search?" +
                                     urllib.parse.urlencode({"q": query, "count": min(limit, 10)}),
                                     headers={"X-Subscription-Token": key})
        return [SearchHit(_strip_tags(r.get("title", ""))[:200], str(r.get("url", "")),
                          _strip_tags(r.get("description", ""))[:300], "brave")
                for r in ((data.get("web") or {}).get("results") or [])[:limit] if r.get("url")]

    def _gemini(self, query: str, request_id: str | None) -> dict[str, Any]:
        from ..providers.gemini import GeminiProvider

        billable = self.settings.gemini_tier == "paid"
        self._reserve(billable=billable, request_id=request_id, provider="gemini")
        provider = GeminiProvider(self.settings.api_key("gemini") or "", self.settings.search_gemini_model,
                                  transport=getattr(self.hub.providers, "_transport", None) if self.hub.providers else None)
        try:
            result = asyncio.run(provider.grounded_search(query, model=self.settings.search_gemini_model))
        except Exception as exc:  # noqa: BLE001 - provider errors carry codes
            code = getattr(exc, "code", type(exc).__name__)
            raise ToolError(f"search_failed:{code}") from None
        if self.hub.usage is not None:
            self.hub.usage.record(provider="gemini", model=result["model"], purpose="search",
                                  input_tokens=result["input_tokens"], output_tokens=result["output_tokens"],
                                  billable=billable, request_id=request_id)
        hits = [SearchHit(s["title"] or s["url"], s["url"], "", "google_grounding").public() for s in result["sources"]]
        return {"provider": "gemini_google_search", "hits": hits, "grounded_answer": result["answer"][:3000],
                "search_queries": result["queries"],
                "search_suggestions": [f"https://www.google.com/search?q={urllib.parse.quote(q)}" for q in result["queries"]]}

    def _reserve(self, *, billable: bool, request_id: str | None, provider: str) -> None:
        budget = self.hub.budget
        if budget is None:
            return
        from ..budget import BudgetExceeded

        try:
            budget.reserve(billable=billable)
        except BudgetExceeded as exc:
            if self.hub.audit is not None:
                self.hub.audit.record(event_type="budget_blocked", status="denied", request_id=request_id,
                                      provider=provider, external=True, error_code=exc.code)
            raise ToolError(exc.code) from None
