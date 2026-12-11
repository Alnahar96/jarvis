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
- [x] Milestone 0.3 (owner-approved: computer intelligence and tool execution) — see below
- [x] Milestone 0.4 (owner-approved: persistent context-aware desktop assistant) — see the end
- [ ] Not approved / not started: Gmail/Calendar, scheduled automation, smart home, remote access

## Milestone 0.3 — checklist ([x] done and tested · [~] implemented, untested or partial · [ ] not done)
### 1 Preservation
- [x] 0.2 features, data and migrations preserved (migration v4 additive; 0.2 tests kept, limits updated deliberately)
- [x] Incremental commits; lightweight (no Docker/vector DB/GPU)
### 2 File intelligence
- [x] 16 formats + code + images; OCR (Tesseract eng/deu/ara) — `test_every_supported_text_format_extracts`, `test_ocr_reads_arabic_german_and_scanned_pdfs`
- [x] Search by name/extension/content/meaning — `test_search_by_name_content_and_meaning`, `test_search_by_extension_and_arabic_content`
- [x] Summaries with page references, terms, deadlines, tables, compare, study overview — `test_local_summary_*`, `test_compare_tables_and_structured_info`
- [x] Incremental index with change detection — `test_incremental_index_detects_new_changed_touched_and_deleted_files`
- [x] Only relevant excerpts to the cloud, only for shared folders — `test_document_text_reaches_a_cloud_model_only_for_shared_folders`
- [x] Embedded instructions treated as untrusted — scenario H
- [~] Windows OCR engine (implemented, untested)
### 3 File management
- [x] Create/rename/copy/move/organize/duplicates, journal + undo, recycle bin, overwrite confirmation + backup
- [x] PDF/DOCX/CSV/Markdown generation incl. Arabic; ZIP create/inspect/safe extract
- [x] Authorized folders, read-only/read-write, path traversal/symlink/archive protections, protected files
- [x] Previews for bulk operations (organize plan, approval previews with plan hash)
### 4 Computer control
- [x] Engine with allowlist, verification, budgets, timeouts, loop protection, STOP, indicator — simulated tests
- [~] Windows backend (SendInput, EnumWindows, UIA via pywinauto, pycaw, clipboard) — untested
- [~] Overlay STOP window (tkinter) — untested (no tkinter in the workspace)
- [x] System resources (psutil, real measurement)
### 5 Screen vision
- [x] On-request capture, OCR, error detection, redaction, retention, indicator, cloud only after approval
- [x] Real capture + OCR on X11 (Xvfb + Chrome)
- [~] Real Gemini/OpenAI vision (documented request shape verified with mocks only)
### 6 Browser and research
- [x] SSRF-safe fetcher, Wikipedia/Gemini/SearXNG/Brave search, citations with URL + time + hash, downloads
- [x] Controlled Playwright browser, separate profile, supervised forms, CAPTCHA detection, AI-site block
- [~] Live internet search/fetch (blocked by the workspace proxy); Edge channel untested
### 7 Developer agent
- [x] Repository analysis, issues, docs gaps, logs, git read-only (no hooks), version compare, diffs + approval
- [x] Sandbox: isolated copy, env scrub, network namespace, CPU/memory/output/time limits, STOP kill (Linux)
- [~] Windows Job Object limits and socket guard — untested
### 8 Pipeline / 9 Agents
- [x] Run states, plan, approvals per task, verification, timeline, cancellation, action budget
- [x] 11 agents with allow-lists, shared policy, audit, bounded execution
### 10 Costs
- [x] EUR 0 default, no auto-switch, grounding/vision counted against budgets, Brave classified billable
### 11 Dashboard
- [x] STOP, timeline, approval previews, files, computer/screen/system, permissions, action history, EN/DE/AR, mobile
### 12 Security
- [x] 11 scopes enforced in code, least privilege, confirmation expiry, task approvals, validation, injection
      defences, rate limits, audit, emergency cancellation, secret redaction, loopback only
### 13 Acceptance scenarios A–H
- [x] Automated end to end (Gemini HTTP mocked, desktop simulated) — `tests/test_v3_acceptance.py`
- [ ] Real Windows/Gemini run — owner (MAN-01 … MAN-12)

## Milestone 0.4 — checklist ([x] done and tested · [~] implemented, untested or simulated only)
- [x] Phase 1 engine: plan, execute, approvals, **auto-resume**, validate, replan, limits, report — `test_v4_engine.py`
- [x] Phase 1 persistent state, cancel, pause, resume, timeouts, retry limits, budgets, **restart recovery**, loop prevention
- [~] Phase 2 Windows: menus, dialogs, Explorer, Office paths (simulated tests; Windows untested); STOP unchanged
- [x] Phase 3 watcher, incremental indexing, deletions, chunk metadata, hybrid RRF, citations, duplicates, summaries, comparison
- [~] Phase 3 multilingual embeddings (model download blocked here; simulated) · [x] cross-language via model translations (mocked AI)
- [x] Phase 4 extraction, dates, source checks, PDF discovery/analysis, structured reports, PDF/DOCX export with links
- [~] Phase 4 real internet search (blocked here) · [x] pricing claims verified 2026-12-10 (Brave billable, Gemini 2.5 grounding free tier, Wikipedia free with rate limits)
- [x] Phase 5 workflows 1-7 (mocked AI, simulated desktop) — `test_v4_workflows.py`, `test_v4_research.py`
- [x] Phase 6 per-tool rules, domain lists, deny-by-default summary, documented limits (SECURITY.md)
- [~] Phase 7 install/start/stop/configure/diagnose PowerShell scripts (not executed) · [x] wizard, diagnostics, Ollama (mocked)
- [x] Phase 8 tests (473 passed), Windows acceptance script, manual instructions, labels

## Milestone 0.5 - checklist ([x] done and tested here · [~] implemented, untested/unverified)
- [x] AUDIT-001 objective-level outcomes, deliverable/criteria checks, regression test - `test_v5_outcomes.py`
- [x] AUDIT-002 two-phase cancellation, effect gate, isolated killable worker - `test_v5_cancellation.py`
- [x] AUDIT-003 code execution off by default, trusted-only, honest labels - `test_v3_web_dev.py`
- [x] AUDIT-004 operation journal, effect log, reconciliation, fresh approval for uncertain repeats - `test_v5_e2e.py`
- [~] AUDIT-005 retrieval benchmark + offline model install (real model not run: download blocked)
- [x] Req 1 approval continuation across a real restart · [x] Req 6 malformed/hostile model output
- [~] Req 7 Windows CI workflow (written, linted, not executed) · [x] db_check
- [x] Req 8 sanitized diagnostics · [x] Req 9 setup page · [x] Req 10/11 light profile, lazy loading, switches
- [x] Req 12 real-process E2E workflows (10)
- [x] Tests: 536 passed, 2 skipped; acceptance AC-01 ... AC-47; UI 19/19; db 4/4; demo 26/26

## Release 0.5.1 - targeted corrections ([x] done and tested here)
- [x] Finding 1 operation-level completion matching - `test_v51_operations.py`
- [x] Finding 2 structural deliverable validation, format vs content, unverifiable never met - `test_v51_validation.py`
- [x] Finding 3 uncertain effects bound to resources, reconciliation / fresh approval - `test_v51_operations.py`, `test_v51_e2e.py`
- [x] Finding 4 memory-limit root cause (mechanism reproduced, fixed) - `test_v5_cancellation.py`
- [x] Schema v7 (additive), 0.5.0 database upgrade verified; diagnostics count unsettled operations
- [ ] Windows execution (CI / laptop) - owner
