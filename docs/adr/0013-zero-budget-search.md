# ADR 0013 — Zero-budget web search

Status: accepted (2026-12-10)

## Context
The owner requires EUR 0 per month by default and official APIs only. Checked 2026-12-10: Brave Search no longer
has a free plan (monthly credits require a card → billable); Gemini Google Search grounding is free on the
free tier only for gemini-2.5-flash/-lite (limited requests per day), not for Gemini 3 models; scraping search
engines violates their terms.

## Decision
Default `JARVIS_SEARCH_PROVIDER=wikipedia` (MediaWiki API, free, no key). Optional: `gemini` (grounding with a
2.5 model, counted against the daily request budget), `searxng` (self-hosted), `brave` (billable, refused unless
paid usage is enabled). No automatic switching. Pages are fetched by JARVIS's SSRF-safe fetcher and cited with URL,
retrieval time and content hash.

## Consequences
+ Works with no key and no cost; sources are verifiable.
− Wikipedia is not a general web search; broader research needs Gemini grounding or SearXNG.
