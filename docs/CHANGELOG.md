# Changelog

## 0.7.0 - 2026-12-13 (integrations, extensions, workflows)
Developed on branch `dev/0.7.0` (the `v0.6.0` and `v0.6.1` tags are unchanged; 0.6.1 is merged in). **Not
production-ready; nothing has run on Windows yet; no connector has been verified with a real account.**

### Added
- **Integration layer** (`app/integrations`): connector interface with typed actions (read/write/send/delete) and
  previews; one HTTP client for all connectors (host allowlist, checked redirects without credential leaks, egress
  gate, retries with back-off and `Retry-After` for safe requests only, local rate limits, timeouts, size caps,
  structured errors with secrets removed, STOP cancellation); OAuth 2.0 with PKCE and single-use state; secrets in
  the Windows Credential Manager / keyring / memory (never a plain file); health checks; inbound webhooks (token,
  optional HMAC, size and rate limits) - ADR 0027.
- **Connectors** (tested against imitations of each API, not live): Gmail, Google Calendar, Google Drive, Outlook
  (mail, calendar), Teams, OneDrive, GitHub, n8n, generic REST APIs, outgoing webhooks, SAP OData v2/v4, Power
  Automate, Dataverse. Tools `list_integrations`, `integration_read` (scope INTEGRATION_READ, default ask; results
  untrusted), `integration_write` (always a confirmation with the exact preview; scope INTEGRATION_WRITE off/ask).
- **MCP client and plugins** (`app/extensions`): stdlib MCP client (stdio, Streamable HTTP; interop-tested against
  the official SDK 2.3.0), owner-configured servers, tool review with change detection, minimal environment, no
  shells, schema check, STOP/timeout/crash kill, Private mode stop, Linux network sandbox, plugin discovery,
  installation (folder/zip, no links or path escapes, hashes), activation, deactivation, removal, upgrade. Tools
  `list_external_tools`, `external_tool` (scope EXTERNAL_TOOLS) - ADR 0026.
- **Workflow engine** (`app/workflows`): task graphs (tool, integration, agent, wait, approval) with dependencies,
  sequential and parallel execution bounded by the mode, persistent queue, cancellation, recovery after restart,
  schedules (once, interval, daily, weekly in local time), webhook and folder triggers, logs, progress, history,
  approvals (data from earlier steps or triggers always needs approval), loop protection, time/token/cost/task
  budgets. Tools `list_workflows`, `workflow_status`, `create_workflow` (always confirmed), `start_workflow`,
  `cancel_workflow_run`.
- **Desktop:** app discovery (Start Menu shortcuts via a stdlib `.lnk` reader, App Paths, Store apps); Store apps on
  the allowlist; `close_window` (polite, never force-quits; reports "save changes?"); `desktop_sequence` (up to 20
  steps approved once, needs every scope its steps need, stops at an unverified step and on STOP).
- **Documents:** `edit_document` - exact find/replace for text, Markdown, CSV and code (diff preview, backup and
  undo or save-as) and Word (always a new file); refuses if the file changed after the preview.
- **Dashboard:** Integrations, Extensions and Workflows dialogs (EN/DE/AR); Private-mode switches for
  integrations and external processes.
- `run_turn(untrusted_input=...)`; resource manager `parallel_capacity()` and listeners; mode listeners.
- Migration v8 (webhook events, workflows, runs, tasks, log).
- Tests: 8 new test files (114 automated tests + 1 opt-in live GitHub check), 13 new browser checks, AC-61 ... AC-67, MAN-30 ... MAN-33; upgrade test that
  runs the released v0.6.0 code from its tag; CI installs the official MCP SDK in a separate venv for interop tests
  and fetches the full history for the upgrade test.

### Changed
- `tests/test_v51_operations.py`: the schema check now accepts newer schema versions (`>= 7`) - v8 is the 0.7.0
  migration; the v6 -> v7 step is still covered.
- `tests/test_tools.py`: the exact tool list includes the 13 new tools.
- Light mode idle memory 61.6 -> 67.4 MB (new modules loaded at start), startup unchanged at 0.63 s.

### Not done / not verified
See [LIMITATIONS.md](LIMITATIONS.md) section 0.7.0.

## 0.6.1 - 2026-12-12 (Windows diagnostics hotfix)
Hotfix path for Windows issues (branch `hotfix/0.6.1`, from the immutable `v0.6.0` tag). No new assistant features.

### Added
- **Doctor** (`doctor.ps1`, `python -m app.doctor`): diagnostics for Python and `.venv` (including a venv whose
  Python was uninstalled), packages vs `constraints.txt`, `pip check`, native library loading with the Visual C++
  hint, `.env` validity and unknown names (never values), folder location (OneDrive, length, non-ASCII), write
  access, disk space, port conflicts with the owning process, extra JARVIS servers and left-over workers, database
  integrity and schema, CPU/RAM, graphics adapters and driver versions (CIM), NVIDIA driver, microphones and speakers
  (audio endpoints), the Windows microphone privacy switch, execution policy, long paths, Controlled Folder Access,
  Edge, Tesseract, Playwright browsers, wake-word models, crash reports and error logs. Works with only the standard
  library, so it runs when the installation is broken (`doctor.ps1` falls back to `py -3.12`).
- **Guided repair** (`-Repair`): a plan showing every command, file edit (values masked) and process; nothing changes
  until `-Apply`, which asks per action; stopping a process always asks; backups (`.env.bak-*`, `.venv.broken-*`);
  admin-only fixes are shown as instructions; a log in `data\repair-log-*.json`.
- **Crash reports**: unhandled errors in the process, threads and HTTP handlers become redacted JSON reports with
  workspace-relative `file:line` frames; `faulthandler` records hard crashes; the 500 response names the report.
- **Export package** (`-Export`): sanitized report, repair plan, crash reports, log tails, `pip freeze`,
  `.vscode/launch.json` + `tasks.json` and a README for debugging in VS Code.
- Windows CI runs the doctor and uploads `doctor.json` and the export (first real run of the Windows probes).
- Acceptance AC-60, MAN-29.

### Verified here
Doctor checks run for real on Linux; the Windows probes (CIM, audio endpoints, registry, policies) were tested
against canned outputs only. 13 new tests.

## 0.6.0 - 2026-12-11 (Interaction and hardware awareness)
First checkpoint of the Master Development Specification (owner decision: one checkpoint, then stop for review;
the 0.5.1 feature freeze was lifted for this checkpoint only). Feature status per item: docs/FEATURE_MATRIX.md.

### Added
- **Hardware detection** (System -> Hardware): CPU, RAM, GPUs, CUDA (usable only when a library enumerated a
  device), local AI backends, storage, power/battery, displays, network, browser-reported audio devices - each with
  source and certainty; probes that fail are reported, not fatal.
- **Six operating modes** - Eco, Light, Hybrid, Power, Private, Auto - plus custom profiles, a comparison table and
  base privacy settings (docs/OPERATING_MODES.md). Modes never change permissions; values you set in `.env` win.
- **Private / offline mode** enforced at call time for every outbound path (cloud AI, web, browser, downloads,
  cloud speech, cloud vision, model downloads, network checks); a running task pauses instead of switching
  provider; Auto can neither enter nor leave Private.
- **Resource manager**: pressure levels from RAM/CPU/battery, background indexing paused, one task at a time with
  a bounded wait (then "busy"), idle models unloaded per mode; a running task is never interrupted.
- **Voice**: hands-free conversation (AudioWorklet capture, voice-activity detection with noise tracking, end of
  speech, barge-in), local "Hey JARVIS" wake word (openWakeWord models on onnxruntime, checksums pinned),
  activation phrases in Arabic/German/English via local Whisper, sentence-by-sentence speech output with eSpeak NG
  (offline) or Windows voices, global microphone mute, microphone/speaker selection, latency metrics
  (docs/VOICE_SETUP.md). Hands-free never sends audio to a cloud engine.
- **Screen**: capture a monitor or a named window; excluded apps (password managers and sign-in prompts always) and
  sensitive regions blacked out **before** OCR; local structured description with errors and dialogs (EN/DE/AR);
  screenshot comparison; owner-started screen watch (memory only, max 30 min, visible banner). Model tools
  `list_monitors`, `compare_screenshots`.
- **Desktop**: optional tray icon, global hotkeys (Ctrl+Alt+J quick window, Ctrl+Alt+M mute, Ctrl+Alt+End STOP;
  conflicts reported, never stolen), compact quick window `/quick`; one shared emergency stop for all of them.
- Setup page: operating-mode step with a recommendation from the detected hardware.
- `install.ps1 -HandsFree` / `-Tray`; settings `JARVIS_TRAY`, `JARVIS_HOTKEYS`, `JARVIS_WAKE_THRESHOLD`,
  `JARVIS_PRIVATE_ALLOWED_HOSTS`, `JARVIS_QUEUE_WAIT_S`; `JARVIS_PROFILE` accepts the six mode names.
- Windows acceptance W-17 ... W-22 (hardware, monitors, Windows voices, hotkey, tray, wake-word cost);
  acceptance AC-52 ... AC-59, manual checks MAN-21 ... MAN-28; feature matrix; ADR 0023-0025.

### Changed
- `standard` profile is now the Hybrid mode (same values). Light stays the default.
- Every dialog has its own STOP strip (the page behind a modal dialog is inert).
- 0.6 API routes register before the 0.3 ones.

### Fixed
- uvicorn had no WebSocket library: the wake-word stream answered 404 on a real server (TestClient hid it).
- `DELETE /api/screen/watch` was shadowed by `/api/screen/{shot_id}`.
- STOP was unreachable while a modal dialog was open (since 0.3).
- The setup page's `.meter` style crushed the dashboard's resource meters (since 0.5).
- In Private mode an outbound tool reached an approval card before it was refused; a mid-run switch paused with a
  misleading "provider not responding" message.
- `JARVIS_WAKE_THRESHOLD` was silently ignored (setting not declared).
- The wake-word availability check imported onnxruntime into the server on every voice-config request.

### Measured (Linux container, 2 vCPU)
Light mode idle 61.6 MB (0.5.1: 59.4), startup 0.63 s (0.53); "Hey JARVIS" while listening +80 MB and 20-30 ms CPU
per second of audio; full suite 670 passed + 2 skipped (opt-in live provider tests); UI 39/39; database 4/4.

### Upgrade notes
Nothing to migrate (database schema unchanged, v7). Your mode starts as Light (or Hybrid if you used
`JARVIS_PROFILE=standard`). For hands-free voice: `install.ps1 -Voice -HandsFree`.

## 0.5.1 - 2026-12-11 (Targeted corrections before real Windows testing - no new features)
Four findings of the independent review of 0.5.0; root causes, evidence (each defect reproduced on the 0.5.0 code),
tests and remaining limits: docs/REVIEW_0_5_1.md. Database schema v7 (additive; 0.5.0 databases upgrade in place).

### Fixed
- **Operation-level completion** (`app/outcome.py`, new `app/opident.py`): a failure, a refused approval or a grammar
  command is settled only by a LATER success of the SAME operation (same tool + same affected resources or normalized
  arguments). 0.5.0 matched by tool name: a successful write of file B "resolved" a failed write of file A. Uncertain
  operations are settled only by reconciliation or a later owner-approved operation on the same resources.
- **Deliverable validation** (new `app/files/validate.py`, in the isolated worker): PDFs parsed (header, EOF, pages),
  DOCX/XLSX/PPTX checked as Office Open XML packages (content types, main part, relationships to sheets/slides, CRC,
  zip-bomb and zip-slip guards), JSON parsed, ZIP checked; 0.5.0 accepted any file starting with `PK\x03\x04`.
  Reports separate format from content. Content criteria read PDF/Word text through the extractor (0.5.0 searched the
  raw bytes and could never match). A criterion that cannot be checked is never counted as met.
- **Crash recovery bound to resources** (`app/orchestrator.py`, `app/execution.py`, `app/approvals.py`): an uncertain
  effect blocks every changing call on the same resources (folder covers contents; desktop/browser channels), whatever
  tool or argument spelling the model uses, until reconciliation or a fresh approval (new reason
  `uncertain_resource`, EN/DE/AR). 0.5.0 only recognized the identical call.
- **Isolated worker memory limit** (`app/isolated_worker.py`): budget on top of the interpreter's startup mappings
  (was an absolute cap that varied per machine); memory exhaustion while a library loads (`ImportError: failed to map
  segment`) is reported as `worker_memory_limit`, not `worker_error`, with the original exception as cause.

### Changed
- Timeline tool events carry operation-identity digests (`ik`, `rk`; no paths). Approvals store their reason.
- Diagnostics report counts of unsettled/settled uncertain operations and a hint when some are unsettled.
- Version 0.5.1.

### Tests
- 46 new (`test_v51_operations.py`, `test_v51_validation.py`, `test_v51_e2e.py`, 3 in `test_v5_cancellation.py`);
  acceptance AC-48 ... AC-51. Changed expectations (2, both stronger or a version literal) listed in REVIEW_0_5_1.md.

## 0.5.0 - 2026-12-11 (Reliability and safety: honest outcomes, crash safety, real stops, safe defaults)
Response to the independent v0.4.0 audit (AUDIT-001 ... AUDIT-005) and the twelve v0.5 requirements - details,
evidence and remaining limits: docs/AUDIT_RESPONSE.md. Database schema v6 (migration keeps all data).

### Added
- **Objective-level outcomes** (`app/outcome.py`): COMPLETED, PARTIALLY_COMPLETED, FAILED, BLOCKED, CANCELLED,
  UNKNOWN_OUTCOME, decided from evidence JARVIS checks itself (requested and planned deliverables on disk, structured
  acceptance criteria, explicit commands, open plan steps, unresolved failures/rejections). `update_plan` accepts
  `deliverables` and `acceptance`; one reminder when the model finishes with open plan steps; the checked outcome is
  appended to the reply and shown in the timeline.
- **Execution lifecycle** (`app/execution.py`): durable operation ids, `operations` table, write-ahead `effect_log`
  with expected hashes, startup reconciliation (done / not_done / partial / unknown), fresh approval required to
  repeat anything uncertain; tracked workers with two-phase cancellation (`stopping` -> `cancelled` only when
  confirmed); effect gate that refuses side effects after cancellation; `/api/workers`.
- **Isolated worker** (`python -m app.isolated_worker`): document parsing in a killable child process with a memory
  cap and idle exit; JSON-lines protocol (no pickle).
- **Browser setup page** `/setup`: AI provider (Gemini key / Ollama model / offline) with a test, microphone test in
  the browser, folders, desktop check; start.ps1 opens it until setup is finished.
- **Light profile** (`JARVIS_PROFILE=light`, default) and **feature switches** (`JARVIS_FEATURE_DESKTOP/BROWSER/
  WEB/SCREEN/VOICE`); Ollama `num_ctx` / `keep_alive` / `num_thread`.
- **Sanitized diagnostics zip** (`python -m app.diagnose`, `diagnose.ps1`, `/api/diagnostics`).
- **Windows CI** `.github/workflows/ci.yml` (Windows, Linux, optional real-model embeddings job);
  `install.ps1 -NonInteractive`, `-ConsoleWizard`.
- Scripts: `db_check.py`, `measure.py`, `verify_embeddings.py`, `embedding_model.py` (offline model with SHA-256
  manifest); Windows acceptance W-16 (performance).
- Tests: 63 new, incl. a real-process E2E harness (`tests/e2e_harness.py`: JARVIS as `python -m app`, killed with
  SIGKILL / `os._exit` at named points, a local server speaking the Ollama API that can misbehave) and seeded random
  model output with safety invariants.

### Changed
- **Code execution is off by default.** `trusted_only` runs tests only for folders marked "trusted code" and says
  "NOT isolated"; the 0.4 value `approval` now means `off`. Test processes die with the operation and with JARVIS.
- A run is `completed` only with outcome COMPLETED; partial, blocked and unverifiable runs end `failed` with the
  outcome as error code (7 test expectations changed accordingly - listed in docs/AUDIT_RESPONSE.md).
- File copies are atomic (temp + rename); uploads, downloads, generated documents and archives commit through the
  effect gate.
- After a restart, calls that never started are reported as not executed, finished ones keep their results, and only
  genuinely uncertain ones are "unknown" (0.4 called all of them unknown).
- Pillow and the Windows UI Automation stack load on first use; the browser status no longer imports Playwright.

### Fixed
- File tasks naming a path such as `work/notes.txt` were routed to the memory agent.
- A cut-off provider response raised an unexpected error; malformed Ollama tool calls crashed the parser.
- A call the owner rejected could be proposed again after the run resumed.
- Windows: killing a venv `python.exe` left the real interpreter running (process trees are killed now).
- Local model servers are reached without any system proxy.

### Upgrade notes
- Existing `.env` files keep working. A copied 0.4 `.env` may still set `JARVIS_WATCH_INTERVAL_S=300` or
  `JARVIS_WEB_MAX_SOURCES=5` - explicit values win over the light profile; delete those lines to use it.
- `JARVIS_CODE_EXECUTION=approval` is read as `off`. Set `trusted_only` and mark folders "trusted code" to run tests.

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
