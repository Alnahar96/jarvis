# ADR 0021 - Light profile, feature switches, lazy loading (0.5)

## Status
Accepted (0.5.0).

## Context
Target hardware: Windows laptop, 16 GB RAM, older 4-core Core i5, no GPU. Several capabilities are heavy (browser
automation, document parsers, UI Automation, embedding models, local LLMs) and not everyone uses all of them.

## Decision
- `JARVIS_PROFILE=light|standard` fills only settings the owner did not set (background passes, limits, parsing
  worker memory cap and idle exit, Ollama context window and keep-alive).
- `JARVIS_FEATURE_DESKTOP/BROWSER/WEB/SCREEN/VOICE`: off = tools hidden and refused, libraries never loaded.
- Heavy libraries load on first use; a test checks a fresh interpreter after startup.
- `.env.example` leaves profile-controlled settings commented out (a test guards this).

## Consequences
+ 59 MB idle on the build machine; the parsing worker frees ~100 MB when idle.
- First use of a feature is slower (import on demand). Laptop numbers must come from W-16 / CI.
