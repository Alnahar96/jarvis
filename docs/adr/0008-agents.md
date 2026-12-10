# ADR 0008 — Agents: rules router by default, sequential bounded delegation, no recursion

Status: accepted (2026-12-10)

## Decision
Six agents defined declaratively (responsibilities, tool allow-lists, timeouts, invocation limits, Pydantic
contracts). The orchestrator routes with deterministic multilingual rules by default (zero cost; free-tier
quota matters) and optionally with one forced `route_request` model call (`hybrid`/`llm`), validated and with a
rules fallback. Subtasks (≤ 3) run sequentially through the existing bounded loop; agents have no delegation
tool; a per-turn model-call budget caps everything. Agents needing a real model or a missing capability say so.

## Consequences
+ Predictable cost and behaviour; strong safety properties carried over from 0.1.
− Rules routing is approximate for ambiguous messages; multi-agent splits need the (paid/quota) model router.
