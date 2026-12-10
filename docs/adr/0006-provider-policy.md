# ADR 0006 — Provider policy: Gemini preferred, OpenAI optional, paid usage off, no failover

Status: accepted (2026-12-10) — supersedes ADR 0005

## Decision
- Provider protocol unchanged (propose-only). Adapters: Gemini `generateContent` (function calling with
  `parametersJsonSchema`, thought signatures echoed) and OpenAI Responses API (`store=false`, encrypted reasoning).
- Plain HTTPS via the standard library (`urllib` in a worker thread): no SDK dependencies, documented API-key auth.
- `JARVIS_ALLOW_PAID_USAGE=false` by default. OpenAI is always billable; Gemini is billable only when the owner
  declares `JARVIS_GEMINI_TIER=paid` (the API cannot tell us whether a project has billing).
- No automatic provider switching. Failures surface as errors; the owner switches explicitly in Settings.
- Retries only for retryable failures (429/5xx/network), capped (default 1), honour Retry-After, never past
  the request deadline. Provider calls only propose actions, so retrying them cannot duplicate side effects.
- Every external call is budgeted (requests, tokens, cost for billable) and logged with list-price estimates.

## Consequences
+ Safe default (free tier or offline), transparent costs, minimal dependencies.
− Request formats are verified against documentation and mocks only until the owner runs the live tests.
