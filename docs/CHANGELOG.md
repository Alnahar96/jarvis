# Changelog

## 0.4.0 — 2026-12-10 (Persistent, context-aware desktop assistant)
### Added
- **Execution engine**: runs are checkpointed after every round (`runs.engine_json`, migration v5). A pending
  approval stops the run; the decision's real result is stored and the task **continues automatically**
  (rejections and expiries are reported to the model). Pause / Continue, automatic pause at request deadline, step
  limit, call budget or provider failure (after one retry); **restart recovery** (`paused (interrupted)`, in-flight
  calls reported as `interrupted_unknown_outcome`). `update_plan` tool for plans and replans; loop protection
  (no repeated failed calls, no duplicate mutating calls, stop after consecutive failed rounds); whole-run budgets
  (rounds, model calls, tokens, active time); final report (actions, verified, failures, approvals, artifacts with
  download links). UI: Pause/Continue, task plan, report card, continuation replies.
- **Knowledge system**: background watcher for folders marked "watch"; hybrid search with Reciprocal Rank Fusion;
  cross-language retrieval via model translations (`also_queries`) and optional local multilingual embeddings
  (`.[embeddings]`, fastembed/ONNX); persistent vectors; artifact download endpoint.
- **Research**: publication dates (meta, JSON-LD, `<time>`, PDF metadata, Last-Modified), retrieval-based source
  checks (HTTPS, status, same site, age, hash, topic overlap between independent sites), public PDF reading and
  discovery, research reports as PDF/DOCX with clickable source links, Wikimedia contact User-Agent option.
- **Windows**: read menus, open menus (approval), detect dialogs/message boxes, reveal files in Explorer, Office
  x86 paths; `scripts/windows_acceptance.py` (real checks W-01 … W-15 on Windows).
- **Security**: per-tool rules (always ask / off, tighten only), owner domain block/allow lists for fetcher and
  browser, deny-by-default summary in SECURITY.md.
- **Windows setup**: `install.ps1`, `start.ps1`, `stop.ps1`, `configure.ps1`, `diagnose.ps1`; first-run setup
  wizard (EN/DE/AR, hidden API key input, `.env` only); diagnostics without secrets; optional **Ollama** local
  provider; `check_env.py` 0.4 checks.
- Tests: engine, knowledge, research, desktop/security, setup, Ollama, Windows script dry run, workflows 1-7;
  acceptance criteria AC-28 … AC-35, UI-03; manual checks MAN-13 … MAN-17; `scripts/ui_check.py`.
- Docs: WINDOWS_SETUP.md (renamed from WINDOWS.md), SECURITY.md (renamed from SECURITY_PRIVACY.md), USER_GUIDE.md,
  ADRs 0015-0017; ARCHITECTURE with engine sequence, run state machine and knowledge diagrams.

### Changed
- `max_tool_rounds` is now per request segment (default 10, cap 25); a run pauses at the limit instead of ending.
- Provider failures after steps were taken pause the run (resumable) instead of ending it as partial.
- Explicit file-search requests ("find files", "Dateien suchen", "ابحث عن ملفات") route to the File agent.
- Chrome in the X11 test runs without network.

### Verification
- Linux build workspace: 473 automated tests passed (see docs/TEST_REPORT.md). Not verified: anything on Windows
  (scripts, desktop backend, overlay, OCR, Edge, sandbox limits), live Gemini/OpenAI/Ollama, live internet search,
  the multilingual model download, real speech.

## 0.3.0 — 2026-12-10 (Computer intelligence and autonomous tool execution)
### Added
- **Security architecture**: 11 permission scopes (FILE_READ … EXTERNAL_DATA_TRANSFER) with off/ask/allow modes
  enforced in `policy.evaluate`; dangerous scopes can never be "allow"; explicitly authorized folders
  (read-only / read-write, cloud flag) with a path guard (realpath containment, traversal, symlinks/junctions,
  device names, protected credential/system files); emergency STOP with cancel tokens, hooks and latch;
  outbound secret redaction; untrusted-content wrapping and escalation for documents, pages, screen text.
- **Runs**: task state machine (pending → planning → awaiting approval → executing → verifying → completed /
  failed / cancelled), execution timeline, plan per route, approvals per task with previews and
  "approve all for this task", cancel, per-run action budget, completion only on tool results.
- **File intelligence**: extraction for PDF, DOCX, XLSX, PPTX, TXT, MD, CSV, JSON, XML, YAML, HTML, code,
  PNG/JPEG; OCR with Tesseract (eng/deu/ara) or Windows OCR; incremental SQLite FTS5 index with change detection;
  search by name, extension, content and meaning; summaries with page references; key terms, deadlines, tables,
  comparison, university-material overviews; code and repository analysis; reports with source citations.
- **File management**: copy, move, rename, create folders, organize (proposal → approval → plan-hash check),
  duplicates, recycle-bin deletion, overwrite with backup, journal + undo, ZIP create/inspect/extract with
  zip-slip/bomb limits, PDF/DOCX/CSV/Markdown generation incl. Arabic shaping.
- **Computer control** (Windows backend + simulation backend): allowlisted app launch with verification,
  open files/folders, windows list/focus/min/max/restore, UI Automation invoke/set text, keyboard and mouse,
  volume, clipboard (read always asks), system resources, not-responding detection; app allowlist, protected
  processes, blocked key combinations, action budgets, repetition detection, timeouts, overlay STOP window,
  fail-safe corner.
- **Screen vision**: active window / screen / region capture on request, local OCR, error detection,
  text locating, redaction, retention, cloud analysis (Gemini/OpenAI) only after EXTERNAL_DATA_TRANSFER approval.
- **Web**: SSRF-safe fetcher (public IPs only, pinned connections, redirect re-checks), search via Wikipedia
  (free default), Gemini grounding (2.5 models), SearXNG or Brave (billable); research with cited sources
  (URL, retrieval time, hash); public document downloads; controlled Playwright browser with its own profile,
  sensitive fields refused, submit only after approval, CAPTCHA/challenge detection, consumer-AI sites blocked.
- **Developer agent**: project analysis, dependencies, issues, documentation gaps, log/traceback analysis,
  read-only git (hooks disabled), version comparison, proposed changes as diffs applied after approval,
  approved test runs in a disposable copy (network namespace on Linux / socket guard on Windows, CPU, memory,
  output and time limits, scrubbed environment, process-tree kill).
- **Agents**: File Intelligence, Computer Control, Vision, Browser and System agents; Research, Study and
  Developer agents extended (11 agents, 83 tools).
- **Dashboard**: STOP button + hotkey, control/capture banner, live execution timeline, approval previews,
  files workspace (folders, explorer, search, upload, document view, history/undo), computer panel (resources,
  apps, windows, screenshots), permissions and action history; EN/DE/AR.
- Database migration v4 (existing data preserved). Acceptance criteria AC-14 … AC-27, scenarios A–H,
  manual checks MAN-06 … MAN-12. New docs: PERMISSIONS, FILE_INTELLIGENCE, COMPUTER_CONTROL, SECURITY_PRIVACY,
  TROUBLESHOOTING, TEST_REPORT; ADRs 0010–0014.

### Changed
- Defaults: `max_tool_rounds` 6, `request_deadline_s` 120, new `max_actions_per_run` 25.
- `needs_real_provider` now means "free text needs a real model"; offline commands work for every agent.
- Offline help lists the 0.3 commands.

### Verification
- Linux build workspace: 422 automated tests (see docs/TEST_REPORT.md). Desktop control on Windows, Windows OCR,
  the overlay, Edge channel, Job Object limits, live Gemini/OpenAI and live web search are **not verified**.

## 0.2.0 — 2026-12-10 (Phases 1.1, 2, 3, 4)
### Added
- **Real AI providers**: Gemini (preferred; generateContent, function calling, thought signatures) and OpenAI
  (Responses API, store=false) adapters; runtime provider/model selection; connection test without tokens.
- Paid usage disabled by default; billable providers gated; no automatic failover; bounded retries;
  per-call token and cost tracking; daily request/token/cost limits; usage dashboard.
- **Voice**: push-to-talk with browser Web Speech API (on-device preferred), optional local faster-whisper,
  opt-in Gemini STT; WAV upload; language auto-detection with manual override; browser text-to-speech with
  per-language voices; disclosure dialogs; cancel/stop controls; text fallback.
- **Memory**: memories table (6 categories, provenance, timestamps, sensitivity, cloud authorization) with
  FTS5 and local hashing embeddings, hybrid ranking, dedup, consent for sensitive data, secret refusal,
  conversation summaries, task/episodic records, retention, export, memory manager UI.
- **Agents**: Orchestrator, Personal Assistant, Memory, Research, Study, Developer with explicit permissions,
  contracts, timeouts, invocation limits, rules/hybrid/LLM routing, sequential delegation, audit.
- UI: settings, provider status, usage, agent activity, memory manager, EN/DE/AR with RTL.
- Docs: ARCHITECTURE, AGENTS, PROVIDERS, VOICE, MEMORY, WINDOWS, ACCEPTANCE, LIMITATIONS, ADR 0006-0009.
- `scripts/acceptance.py` (automated acceptance checklist); demo extended (17 checks).
- Schema v2 and v3 migrations (existing notes migrated into memory, not shared).

### Fixed during development (found by tests)
- Tool-schema compactor removed a parameter named `title` (would have hidden it from Gemini).
- Arabic article prefixes created false memory similarity; embedder now stems (hashing-v2, auto re-embedding).
- Preferences unrelated by keywords were never retrieved; authorized preferences are now standing context.
- Escalated intent tools would have crashed approval creation without a summarizer (generic summary added).

### Changed
- Settings: `JARVIS_API_KEY`/`JARVIS_MODEL` replaced by provider-specific variables; `JARVIS_PROVIDER` accepts
  `fake|gemini|openai`. Duplicate notes are no longer saved twice.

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
