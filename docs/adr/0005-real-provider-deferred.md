# ADR 0005 — Real model adapter deferred until the owner chooses a provider

Status: accepted (2026-12-10) — open decision for the owner

## Context
The blueprint asks for one optional real adapter (OpenAI or Anthropic) "based on owner credentials" and
says to pick a currently documented model only after checking provider docs. A Claude subscription does
not include API credits; API usage is billed separately.

## Decision
Release 0.1 ships the provider protocol, the fake adapter, budget enforcement for `external` providers and
config placeholders (`JARVIS_API_KEY`, `JARVIS_MODEL`). Setting `JARVIS_PROVIDER=openai|anthropic` fails at
startup with a clear message instead of silently doing nothing.

## Next step (needs owner approval)
1. Owner picks the provider, creates an API key with a billing cap, and puts it only in `.env`.
2. Implement one adapter (structured tool calling, 30 s timeout, token accounting, no key in logs).
3. Add an opt-in smoke test (`JARVIS_SMOKE_TEST=1`), excluded from the default offline test run.
