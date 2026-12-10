"""Publication dates and source checks for web research (0.4).

Dates come from what the page itself declares (meta tags, JSON-LD, <time>), PDF metadata, or the HTTP
Last-Modified header - in that order. They are reported with their origin, because a declared date is a claim of
the publisher, not a verified fact.

"Verification" here means checks JARVIS can actually perform: the page was fetched over HTTPS from the domain the
link pointed to, with HTTP 200, a stable content hash, no prompt-injection or bot-challenge signals, a declared
date, and topic overlap with other independent sources (different domains). It does not judge whether statements
are true; the report says so.
"""

from __future__ import annotations

import re
import urllib.parse
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any

_META_KEYS = ("article:published_time", "og:published_time", "datepublished", "date", "dc.date.issued", "dc.date",
              "dcterms.date", "citation_publication_date", "citation_date", "pubdate", "publish-date",
              "publication_date", "sailthru.date", "parsely-pub-date")
_META_RE = re.compile(r"<meta\b[^>]*>", re.I)
_ATTR_RE = re.compile(r'([a-zA-Z_:.\-]+)\s*=\s*("([^"]*)"|\'([^\']*)\')')
_JSONLD_RE = re.compile(r'"datePublished"\s*:\s*"([^"]{8,40})"', re.I)
_JSONLD_MOD_RE = re.compile(r'"dateModified"\s*:\s*"([^"]{8,40})"', re.I)
_TIME_RE = re.compile(r"<time\b[^>]*datetime\s*=\s*[\"']([^\"']{8,40})[\"']", re.I)
_ISO_RE = re.compile(r"(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2})(?::(\d{2}))?)?")
_PDF_RE = re.compile(r"D:(\d{4})(\d{2})?(\d{2})?")


def _date(value: str) -> str | None:
    """Normalize a date string to YYYY-MM-DD (None if it is not a plausible date)."""
    value = (value or "").strip()
    m = _ISO_RE.search(value)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    else:
        p = _PDF_RE.search(value)
        if not p:
            return None
        y, mo, d = int(p.group(1)), int(p.group(2) or 1), int(p.group(3) or 1)
    if not (1990 <= y <= 2100 and 1 <= mo <= 12 and 1 <= d <= 31):
        return None
    return f"{y:04d}-{mo:02d}-{d:02d}"


def html_dates(raw: str) -> dict[str, str | None]:
    head = raw[:300_000]
    published = modified = origin = None
    for tag in _META_RE.findall(head):
        attrs = {k.lower(): (v1 if v1 else v2) for k, _, v1, v2 in _ATTR_RE.findall(tag)}
        key = (attrs.get("property") or attrs.get("name") or attrs.get("itemprop") or "").lower()
        if key in _META_KEYS and attrs.get("content"):
            value = _date(attrs["content"])
            if value and published is None:
                published, origin = value, f"meta:{key}"
        if key in ("article:modified_time", "og:updated_time", "datemodified", "last-modified") and attrs.get("content"):
            modified = modified or _date(attrs["content"])
    if published is None:
        m = _JSONLD_RE.search(head)
        if m and _date(m.group(1)):
            published, origin = _date(m.group(1)), "json-ld:datePublished"
    if modified is None:
        m = _JSONLD_MOD_RE.search(head)
        modified = _date(m.group(1)) if m else None
    if published is None:
        m = _TIME_RE.search(head)
        if m and _date(m.group(1)):
            published, origin = _date(m.group(1)), "html:time"
    return {"published": published, "modified": modified, "date_source": origin}


def header_modified(headers: dict[str, str] | None) -> str | None:
    value = (headers or {}).get("last-modified")
    if not value:
        return None
    try:
        return parsedate_to_datetime(value).astimezone(timezone.utc).strftime("%Y-%m-%d")
    except (TypeError, ValueError):
        return None


def pdf_date(meta: dict[str, Any]) -> str | None:
    for key in ("/CreationDate", "/ModDate", "creation_date", "created"):
        if meta.get(key):
            return _date(str(meta[key]))
    return None


def domain(url: str) -> str:
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def site(url: str) -> str:
    """Rough registrable domain (last two labels; three for e.g. co.uk / com.au) for independence checks."""
    parts = domain(url).split(".")
    if len(parts) >= 3 and parts[-2] in ("co", "com", "ac", "gov", "org", "edu", "net") and len(parts[-1]) == 2:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def age_days(date: str | None, now: datetime) -> int | None:
    if not date:
        return None
    try:
        then = datetime.strptime(date, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except ValueError:
        return None
    return max(0, (now - then).days)


def verify_sources(sources: list[dict[str, Any]], now: datetime) -> dict[str, Any]:
    """Adds a `verification` dict to every source and returns a summary for the report."""
    from ..files.analysis import key_terms

    terms = {s["n"]: {t.lower() for t in key_terms(s.get("_text", ""), 15)} for s in sources}
    for s in sources:
        others = [o for o in sources if o["n"] != s["n"] and site(o["url"]) != site(s["url"])]
        corroborated = [o["n"] for o in others if len(terms[s["n"]] & terms[o["n"]]) >= 3]
        requested, final = s.get("requested_url") or s["url"], s["url"]
        s["verification"] = {
            "https": final.startswith("https://"),
            "http_ok": s.get("http_status") == 200,
            "same_site_as_link": site(requested) == site(final),
            "published": s.get("published"),
            "date_source": s.get("date_source"),
            "age_days": age_days(s.get("published") or s.get("modified"), now),
            "injection_warning": bool(s.get("injection_warning")),
            "topic_overlap_with": corroborated,
            "sha256": s.get("sha256"),
        }
    sites = {site(s["url"]) for s in sources}
    return {"sources": len(sources), "independent_sites": len(sites),
            "with_date": sum(1 for s in sources if s.get("published")),
            "https": sum(1 for s in sources if s["url"].startswith("https://")),
            "note": "Checks are about where and how the sources were retrieved, not about whether their claims "
                    "are true. Compare the cited passages before relying on them."}
