# Changelog

## 0.1.0 — 2026-12-10 (Phase 0 + Phase 1, text MVP)
### Added
- Project foundation: CLAUDE.md, status/checklist/ADR/runbook/threat-model docs, typed settings, test harness.
- FastAPI backend bound to 127.0.0.1 with `/health`, chat, tasks, notes, history, approvals and audit APIs.
- Deterministic offline fake provider with an English/German/Arabic command grammar.
- Bounded orchestrator (≤4 tool rounds, 30 s provider timeout, request deadline, partial-result reporting).
- Typed tools: get_time, create/list/complete task, save/list/delete note, clear history.
- Static permission matrix and one-time, expiring, session-bound approval protocol.
- SQLite persistence with migrations; idempotency keys; redacted audit log; rate limit and daily budget.
- Local auth: per-launch HttpOnly SameSite=Strict cookie, CSRF token, Origin/Host/loopback checks, strict CSP.
- Web UI (dark navy/cyan): status orb, chat with RTL support, tool activity, audit panel, tasks & memory drawer,
  confirmation cards, keyboard navigation, reduced-motion and high-contrast support.
- `scripts/check_env.py` (prerequisites) and `scripts/demo.py` (live demo with process restart).
- 186 automated tests (offline).

### Fixed during verification
- Hidden reload banner was visible (CSS `display` overrode `[hidden]`).
- Arabic replies showed dates reversed (bidi); dates/times are now wrapped in LTR isolates.
- Missing favicon caused a console 404.
