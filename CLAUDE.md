# CLAUDE.md — permanent instructions for coding agents working on JARVIS

## Source of truth
- `JARVIS_Engineering_Blueprint.md` / `.pdf` (v1.0) is the baseline specification; the owner-approved
  milestone 0.2 (Phases 1.1, 2, 3, 4) extends it. Later items are backlog, **not** permission.
- `docs/PROJECT_STATUS.md` records what is implemented and verified (and what is only mocked). Read it first.
- `docs/ACCEPTANCE.md` + `scripts/acceptance.py` define the acceptance criteria. ADRs live in `docs/adr/`.

## Current state
- Release **0.2.0**. Owner verification pending (live Gemini, real speech, Windows). Stop and report after
  fixing what that verification reveals; the next milestone needs explicit owner approval.
- Out of scope until approved: unrestricted computer control, file/shell access, smart home,
  autonomous background execution, Gmail/Calendar, remote access.

## Session workflow
1. Read this file, PROJECT_STATUS.md, LIMITATIONS.md; run `git status`, the tests and `scripts/acceptance.py`.
2. Plan briefly; ask before new external services, paid resources, or irreversible actions.
3. Tests first for new risks; small commits; run the checks. **Never claim a test passed without running it.**
   Distinguish verified / mocked / untested in every report.
4. Update PROJECT_STATUS.md, CHANGELOG.md, and the topic docs you touched.

## Commands (Windows PowerShell, project root)
```powershell
.venv\Scripts\python -m pip install -e ".[dev]" -c constraints.txt
.venv\Scripts\python -m pytest -q                  # offline; autouse guard blocks network
.venv\Scripts\python scripts\acceptance.py
.venv\Scripts\python scripts\demo.py
.venv\Scripts\python -m app
$env:JARVIS_LIVE_TESTS="1"; .venv\Scripts\python -m pytest -q -m live   # opt-in, real API
```

## Architecture (see docs/ARCHITECTURE.md)
main.py (API) · security.py · orchestrator.py (orchestrator agent + bounded loop) · agents/ · policy.py ·
approvals.py · providers/ (fake, gemini, openai, http, manager, policy, pricing) · memory/ · voice/ ·
tools/ · budget.py · audit.py · static/ (ES modules, no build step).

## Non-negotiable rules
- Bind to `127.0.0.1` only. No wildcard CORS, no remote access.
- The model proposes; the server decides. New tools need Pydantic args (`extra="forbid"`), an explicit
  permission level, and must be added to agent allow-lists deliberately. Agents cannot call agents.
- Destructive actions use the approval protocol. Sensitive memories need consent; secrets are never stored.
- Paid usage stays off unless the owner enables it in `.env`. Never add automatic provider failover.
- Cloud models receive only authorized, non-sensitive memories, bounded in size, as untrusted data.
- Voice: push-to-talk only, disclose before audio leaves the computer, never store raw audio.
- Secrets only in env/`.env`; never log, commit, echo or put them in URLs; never ask the owner to paste keys into chat.
- Default tests must never touch the network; external providers are tested with mocks; live tests are opt-in
  and paid ones need `JARVIS_LIVE_TESTS_ALLOW_PAID=1`.
- Preserve data and migrations: add a new migration, never edit a released one.
- Keep it lightweight: no Docker, vector DB, GPU requirement, Redis, LangGraph, Kubernetes.

## Conventions
- Python 3.12, type hints, `from __future__ import annotations`, explicit UTF-8.
- UTC ISO-8601 storage; convert to `JARVIS_TIMEZONE` for display/tools.
- Error responses `{"error": {"code", "message", "detail?"}, "request_id"}` — never stack traces.
- UI: `textContent` only, `dir="auto"` for user/model text, all strings in `static/i18n.js` (EN/DE/AR).
