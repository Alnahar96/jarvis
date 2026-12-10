# CLAUDE.md — permanent instructions for coding agents working on JARVIS

## Source of truth
- `JARVIS_Engineering_Blueprint.md` / `.pdf` (v1.0, 10 Dec 2026) is the authoritative specification.
  MUST requirements are mandatory. Later phases are backlog, **not** permission to implement them.
- `docs/PROJECT_STATUS.md` records what is actually implemented and verified. Read it before any work.
- `docs/IMPLEMENTATION_CHECKLIST.md` tracks requirement-level progress.
- Architecture decisions live in `docs/adr/`. Add a new ADR for any significant decision.

## Current phase
- Release **0.1** (Phase 0 + Phase 1) is implemented. **Stop at the phase gate.**
- Phase 2 (voice) or anything later starts only after the owner (Bahaa) explicitly approves it.

## Session workflow (every session)
1. Read this file, `docs/PROJECT_STATUS.md`, and the blueprint section for the approved phase.
2. Run `git status`, `git diff`, and the test suite before changing anything.
3. Propose a short plan; ask before major architectural changes, new external services,
   paid resources, or irreversible actions.
4. Write tests first for new risks. Make small, reviewable diffs.
5. Run the checks. **Never claim a test passed without executing it.** Report real output.
6. Update `docs/PROJECT_STATUS.md` (version, phase, requirements, commands, test counts,
   decisions, security issues, costs, next three tasks) and `CHANGELOG.md`.

## Commands (Windows PowerShell, from the project root)
```powershell
py -3.12 -m venv .venv                      # or: python -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"
.venv\Scripts\python -m pytest -q           # all tests, offline, no API key
.venv\Scripts\python -m app                 # start on http://127.0.0.1:8000
.venv\Scripts\python scripts\demo.py        # scripted live demo incl. restart
.venv\Scripts\python scripts\check_env.py   # prerequisite check
```
Linux/macOS: replace `.venv\Scripts\python` with `.venv/bin/python`.

## Architecture (modular monolith)
- `app/main.py` FastAPI app + routes + error handlers; `app/security.py` loopback/Host/Origin/CSRF/cookie guard.
- `app/orchestrator.py` bounded tool loop (≤4 tool rounds, ≤30 s provider timeout, request deadline).
- `app/providers/` provider protocol + deterministic `FakeProvider`. No real adapter yet (owner must choose).
- `app/tools/` typed tools (Pydantic args), registry, executor (transactions, idempotency, read retry).
- `app/policy.py` static permission matrix; `app/approvals.py` one-time, expiring, session-bound approvals.
- `app/db.py` SQLite schema + migrations (`PRAGMA user_version`); `app/audit.py` redacted audit + log redaction.
- `app/static/` plain HTML/CSS/JS UI. No build step, no frameworks.

## Non-negotiable rules
- Bind to `127.0.0.1` only. Never add `0.0.0.0`, wildcard CORS, or remote access.
- No shell execution, arbitrary file access, browser automation, email, or background jobs in 0.1.
- The model proposes; the server decides. Model text or retrieved content never authorizes an action.
  New tools must be registered with an explicit permission level and Pydantic args (`extra="forbid"`).
- Destructive actions (delete note, clear history) require the approval protocol.
- Secrets: environment variables / `.env` only (git-ignored). Never log, commit, echo, or put them in URLs.
  Never ask the owner to paste secrets into chat.
- Default tests must never touch the network (enforced by the autouse guard in `tests/conftest.py`).
- Preserve existing data and migrations; add a new migration instead of editing an old one.
- Do not install system-wide software or enable unrestricted permissions without explicit approval.
- Keep it lightweight (low-performance Windows laptop): no Docker, vector DB, LangGraph, Redis, Kubernetes.

## Conventions
- Python 3.12, type hints, `from __future__ import annotations`, UTF-8 everywhere (explicit `encoding="utf-8"`).
- Store timestamps in UTC ISO-8601; convert to `JARVIS_TIMEZONE` only for display.
- Error responses: `{"error": {"code", "message"}, "request_id"}` — never stack traces.
- UI: build DOM with `textContent` (never `innerHTML` for user/model content); `dir="auto"` for messages.
