# Implementation checklist

> Release 0.2 (Phases 1.1–4) is tracked in [ACCEPTANCE.md](ACCEPTANCE.md); this file covers Phases 0–1.

Legend: [x] done and verified by executed tests/demo · [~] done, needs owner verification on Windows · [ ] not done

## Phase 0 — Foundation (gate: clean install + health endpoint)
- [x] Git repository initialized (`main` branch), `.gitignore` (.env, data/, logs/, .venv/, backups), `.gitattributes`
- [x] `CLAUDE.md` with permanent agent instructions
- [x] `docs/PROJECT_STATUS.md`, this checklist, ADRs, runbook, threat model, `CHANGELOG.md`
- [x] `pyproject.toml` (Python ≥3.12, runtime + dev extras), `constraints.txt` with verified versions
- [x] Typed settings `app/config.py` (`JARVIS_*`, `.env`), `.env.example` without secrets
- [x] Test harness (pytest, offline network guard in `tests/conftest.py`)
- [x] `GET /health` → status + mode (`test_health_is_public_but_minimal`)
- [x] Clean install in a fresh venv → 186 tests passed (Linux, Python 3.12.3)
- [~] Clean install on the owner's Windows laptop (`scripts/check_env.py` provided)

## Phase 1 — Text MVP 0.1 (gate: complete offline demo + optional real-provider smoke test)

### Functional requirements
- [x] FR-01 Chat in Arabic, German, English; Unicode preserved — `test_multilingual_replies`, `test_arabic_and_german_content_preserved_end_to_end`, `test_unicode_roundtrip`
- [x] FR-02 Current time for configured IANA timezone (default Europe/Berlin) — `test_get_time_converts_to_iana_timezone` (incl. DST switch)
- [x] FR-03 Create / list / complete local tasks — `test_task_lifecycle_and_utc_storage`
- [x] FR-04 Explicit remember / list / delete notes (delete with confirmation) — approval tests in `test_api_chat.py`
- [x] FR-05 Conversation history saved locally and clearable (UI button + confirmed chat command) — `test_history_is_saved_and_can_be_cleared`, `test_clear_history_via_chat_needs_confirmation`
- [x] FR-06 Shows fake provider vs real model (`provider.kind`, UI tag, header badge) — `test_chat_response_contract`
- [x] FR-07 Action results and request IDs displayed (UI tool-activity panel, `X-Request-ID`) — `test_request_id_header_matches_body`, browser check
- [x] FR-08 Restart without losing tasks/notes — `test_full_offline_demo_with_restart` + live `scripts/demo.py` (real process restart)

### Non-functional requirements
- [x] NFR-01 Bind to 127.0.0.1 only (config validation + loopback-peer and Host checks)
- [x] NFR-02 Tests and demo need no API key or internet (autouse socket guard; demo uses fake provider)
- [x] NFR-03 Secrets never logged/committed (redaction filter, SecretStr, .gitignore) — `test_session_and_csrf_tokens_never_logged`, `test_api_key_is_never_rendered`
- [x] NFR-04 No shell, file access, browser automation, email or background jobs (none registered; denylist)
- [x] NFR-05 Bounded loop (≤4 rounds), timeouts, deadline, safe errors — `test_orchestrator.py`
- [x] NFR-06 Readable RTL Arabic + keyboard accessibility — `dir="auto"`, bidi isolates, browser check of RTL direction and Tab order
- [~] NFR-06 manual check on Windows (Segoe UI rendering, screen reader) — not done by the agent

### Contracts
- [x] Repository layout per blueprint section 04
- [x] HTTP interface: `/health`, `POST /api/chat`, `GET /api/tasks`, `GET /api/notes`, `DELETE /api/sessions/{id}`, `GET /api/audit` (+ `GET /api/sessions/{id}/messages`, `POST /api/approvals/{id}`)
- [x] Status codes: 400/422 invalid input, 401/403 auth, 404, 409 conflicts/approvals, 413 body size, 429 rate/budget, 503 provider
- [x] Local auth: HttpOnly SameSite=Strict cookie, CSRF, Origin/Host checks, no CORS
- [x] Tool contracts with Pydantic schemas, length limits, UTC storage, request IDs
- [x] Idempotency keys + transactions (no duplicate tasks) — `test_duplicate_request_does_not_duplicate_tasks`
- [x] Permission matrix + approval protocol (random ID, immutable args hash, session binding, expiry, one-time)
- [x] SQLite schema with foreign keys, indexes, schema version, migrations
- [x] Audit events redacted (metadata only)
- [x] Budgets: max tokens config, 4 tool rounds, rate limit, daily request/token budget for external providers

### Gate items
- [x] Complete offline demo (automated + live process with restart: 14/14 checks)
- [~] Optional real-provider smoke test — implemented as opt-in `pytest -m live` (Gemini/OpenAI); needs the owner's key

## Later phases
- [x] Milestone 0.2 (owner-approved scope: provider integration, voice, memory, agents) — see ACCEPTANCE.md
- [ ] Not approved / not started: Gmail/Calendar, desktop/file access, scheduled automation, smart home, remote access
