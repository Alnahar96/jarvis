# ADR 0002 — Deterministic two-phase fake provider with a command grammar

Status: accepted (2026-12-10)

## Context
Release 0.1 must work without API keys or internet, yet exercise the same pipeline a real model will use.

## Decision
`FakeProvider` implements the same `Provider` protocol as future real adapters. Round 0 parses the user's
command (EN/DE/AR grammar, `docs/COMMAND_GRAMMAR.md`) into **structured tool calls**; the next round receives
the server's actual `ToolResult`s and formats the reply from them. It never executes anything itself and
never reports success that did not happen. Responses carry `provider.kind = "fake"` (FR-06).

## Consequences
+ Full demo and all tests run offline and deterministically.
+ The orchestrator, policy, approvals and audit are exercised exactly as with a real model.
− Only fixed commands are understood; free-form chat requires a real provider (ADR 0005).
