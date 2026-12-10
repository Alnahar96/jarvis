# AI provider configuration guide

JARVIS works offline with the deterministic **fake** provider. Real providers are optional:
**Google Gemini** (preferred) and **OpenAI** (optional, always billed).

> Subscriptions are not API access. Google AI Pro and ChatGPT Plus are consumer subscriptions; they do not
> include general-purpose API usage. The Gemini API has its own free tier (separate API key from Google AI
> Studio); the OpenAI API is pay-as-you-go.

## What was verified (2026-12-10, from stored copies of official documentation)
| Fact | Source |
|---|---|
| Gemini REST: `POST https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent`, header `x-goog-api-key`; REST example uses `gemini-3.5-flash` | ai.google.dev function-calling docs |
| Function calling: `tools[].functionDeclarations[]`, `parametersJsonSchema` supported, modes AUTO/ANY/NONE/VALIDATED, `allowedFunctionNames` | ai.google.dev API reference (FunctionCallingConfig), Vertex FunctionDeclaration reference |
| Gemini 3+/4 require the `thoughtSignature` of function-call parts to be sent back unchanged (else HTTP 400); results go in a `user` turn as `functionResponse` | ai.google.dev "Thought signatures" |
| Free tier available for `gemini-3.5-flash`, `gemini-3.1-flash-lite`, `gemini-2.5-flash`, `gemini-2.5-flash-lite`, `gemini-embedding-001`; free-tier content is "used to improve our products: Yes", paid: "No" | ai.google.dev/gemini-api/docs/pricing |
| Free-tier rate limits are shown per project only in AI Studio (aistudio.google.com/rate-limit); RPD resets at midnight Pacific time | ai.google.dev rate-limits |
| Gemini audio input: WAV, MP3, AIFF, AAC, OGG, FLAC; 25 tokens per second | ai.google.dev audio docs |
| OpenAI Responses API: function tools `{type, name, description, parameters, strict}`, `function_call` items with `call_id`, results as `function_call_output`; reasoning items must be passed back | developers.openai.com function-calling guide |
| `gpt-5.4-mini`: $0.75 input / $4.50 output per 1M tokens, function calling supported | developers.openai.com model page |

**Not verified live**: this workspace has no API keys and cannot reach the provider hosts. All provider tests
are mocked; run the opt-in live tests on your machine (below). Model names and prices change — check
before relying on them, and override with `JARVIS_*_MODELS` / `JARVIS_PRICE_OVERRIDES`.

## Gemini (recommended)
1. Create an API key in Google AI Studio (project **without** billing for the free tier).
2. Put it in your private `.env` (never in `.env.example`, never in chat):
   ```
   JARVIS_GEMINI_API_KEY=...
   JARVIS_PROVIDER=gemini          # or select it at runtime in Settings
   JARVIS_GEMINI_TIER=free
   JARVIS_GEMINI_MODEL=gemini-3.5-flash
   ```
3. Start JARVIS, open **Settings → AI provider → Test connection** (lists models, uses no tokens).
4. Privacy: free-tier prompts/responses may be used by Google to improve products. Memories are only sent if
   you authorized them (per memory). Sensitive memories are never sent by default.

If you enable billing on that Google project, set `JARVIS_GEMINI_TIER=paid`; JARVIS will then refuse to use
Gemini unless `JARVIS_ALLOW_PAID_USAGE=true` and a `JARVIS_DAILY_COST_LIMIT_USD` are set.

## OpenAI (optional, billed)
```
JARVIS_OPENAI_API_KEY=...
JARVIS_ALLOW_PAID_USAGE=true        # required: OpenAI API usage is always billed
JARVIS_DAILY_COST_LIMIT_USD=0.50    # local estimate; also set a hard limit in the OpenAI dashboard
JARVIS_OPENAI_MODEL=gpt-5.4-mini
```
Requests use `store=false` with encrypted reasoning items, so nothing needs to be stored at OpenAI.

## Safety and cost controls
| Control | Setting / behaviour |
|---|---|
| Paid usage off by default | `JARVIS_ALLOW_PAID_USAGE=false`; billable providers cannot be activated (startup error or 409 in UI) |
| No automatic switching | a failing provider returns an error; JARVIS never fails over to another (billable) provider |
| Timeouts | ≤ 30 s per call (`JARVIS_PROVIDER_TIMEOUT_S`), request deadline (`JARVIS_REQUEST_DEADLINE_S`) |
| Retries | `JARVIS_PROVIDER_MAX_RETRIES` (default 1) for 429/5xx/network only, honours `Retry-After`, never beyond the deadline |
| Request limits | rate limit/min, daily requests, daily tokens, daily cost (billable only), ≤ 12 model calls per turn |
| Token tracking & cost | every call logged in `usage_events`; list-price estimates (`app/providers/pricing.py`); free tier billed 0 |
| Key handling | env/.env only; registered with log redaction; never in URLs (Gemini uses a header) |

## Opt-in live tests
```powershell
$env:JARVIS_LIVE_TESTS = "1"
.venv\Scripts\python -m pytest -q -m live tests\test_live_providers.py
# OpenAI additionally needs: $env:JARVIS_LIVE_TESTS_ALLOW_PAID = "1"
```
They list models, then send one tiny Arabic tool-calling request on a temporary database.
