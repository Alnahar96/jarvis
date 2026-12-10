# JARVIS Engineering Blueprint

# Build your own JARVIS
Master blueprint  |  implementation contract for Claude Code


## Primary objective
Build a working assistant incrementally, with a demonstrable release at every milestone. Claude Code implements the repository; JARVIS itself runs independently using a configurable model provider. A Claude subscription does not automatically include model API credits.


Diagram (top to bottom): Owner   voice / text -> JARVIS   understand + decide -> Memory / Tools / Safety -> Useful action   verified result


## Reading map
02 — Handoff and setup   •   03 — Architecture   •   04 — MVP contract
05 — Repository and API   •   06 — Agent execution   •   07 — Security
08 — Memory and data   •   09 — Voice and UI   •   10 — Integration
11 — Roadmap   •   12 — Validation and deployment   •   13 — Prompts and sources


# 01 / Start here
Instructions for the coding agent and project owner


## Claude Code operating contract
Read this entire document before editing. Treat MUST requirements as mandatory; later phases are backlog, not permission to implement everything now. Inspect the workspace, OS, Python version and Git state. If an existing repository exists, preserve its contents. Propose a short plan and request approval before major architectural changes or external side effects. Implement phase 0 and phase 1 only on the first run.


## Owner setup (Windows PowerShell)
Install Python 3.12, Git and Claude Code using official instructions if missing. Open a terminal in a new project folder. Copy the PDF and optional Markdown blueprint there before launching Claude Code. Do not execute arbitrary internet installation scripts without reviewing them.


```
mkdir jarvis
cd jarvis
# Copy JARVIS_Engineering_Blueprint.pdf into this folder
# Optional: copy JARVIS_Engineering_Blueprint.md too
claude
```


## First message to Claude Code
Read @JARVIS_Engineering_Blueprint.md (or the PDF if supported). Follow the specification exactly. Create CLAUDE.md and docs/PROJECT_STATUS.md first. Implement phases 0 and 1 only, with a deterministic fake provider and tests. Run tests and the local demo. Report actual results, commands, remaining blockers and next steps. Stop at the phase gate.


## Working discipline
Use small reviewable diffs. Never claim a test passed without executing it. Record dependency versions, environment setup and decisions. Never request that the owner paste secrets into chat. Do not install system-wide software or enable unrestricted permissions without explicit approval.


# 02 / Architecture
Modular monolith first; distributed components only when justified


Diagram (top to bottom): Local browser   text + status -> FastAPI   API boundary -> Orchestrator   provider adapter + policy -> Tool registry / Memory service / Audit service -> SQLite   local data -> External LLM   optional HTTPS


## Runtime boundaries
Browser sends authenticated requests to loopback backend. Backend owns secrets, policy and persistence. Model provider receives only minimal necessary context; it proposes actions, never executes them. Tools are typed Python functions. SQLite stores application data. Cloud inference reduces laptop load. Diagram is logical: the model adapter is called directly by the orchestrator, not via SQLite.


## Technology decisions
Python 3.12, FastAPI, Pydantic, SQLite, pytest, minimal HTML/CSS/JavaScript served by backend. Use a provider protocol with fake adapter and one optional real API adapter (OpenAI or Anthropic; choose one based on owner credentials). Avoid Docker, vector databases, LangGraph, Redis and Kubernetes in MVP. Reconsider them only with measured need.


## Quality attributes
Local-first, understandable, replaceable components, explicit permissions, reproducible builds and bounded costs. Default to single-user operation. All external connections disabled unless configured. No claim of production-grade security until independently reviewed.


# 03 / MVP scope
Release 0.1: useful text assistant, no autonomous side effects


## Functional requirements (MUST)
FR-01: chat in Arabic, German and English; preserve Unicode. FR-02: return current time for configured IANA timezone (default Europe/Berlin). FR-03: create/list/complete local tasks. FR-04: explicitly remember/list/delete user notes. FR-05: save conversation history locally and clear it. FR-06: show whether an answer came from a fake provider or a real model. FR-07: display action results and request IDs. FR-08: restart without losing tasks or notes.


## Non-functional requirements (MUST)
NFR-01: bind to 127.0.0.1 only. NFR-02: fake-mode tests and demonstration need no API key or internet. NFR-03: secrets never logged or committed. NFR-04: no shell, arbitrary file access, browser automation, email sending or background jobs in MVP. NFR-05: bounded agent loop, timeouts and safe error messages. NFR-06: readable RTL Arabic chat and keyboard accessibility.


## Demo scenario
Start the app in fake mode. Ask: What time is it? Add a task: Study integration. List tasks. Save an explicit note: Prefer Arabic. Restart the application. List tasks and notes. Mark the task complete. Delete the note. Show audit events and verify that no external provider was contacted. Fake mode may support a documented deterministic command grammar; natural language flexibility requires a real provider.


## Out of scope
Always-on microphone, autonomous agents, remote access, access to the whole filesystem, device control, payments and physical-world actions. These are future candidates and require distinct risk assessments.


# 04 / Repository and API
Concrete implementation layout and data contracts


```
jarvis/
  app/
    main.py           # FastAPI app, static UI
    config.py         # typed environment settings
    orchestrator.py   # bounded tool loop
    providers/        # protocol, fake, optional real
    tools/            # registry, time, tasks, notes
    policy.py         # authorization / validation
    db.py             # schema and transactions
    audit.py          # redacted events
    static/           # index.html, app.js, style.css
  tests/              # unit + API + integration
  docs/               # ADRs, status, runbook, threat model
  CLAUDE.md  README.md  pyproject.toml
  .env.example  .gitignore
```


## HTTP interface
GET /health returns status and mode. POST /api/chat accepts {message, session_id?}; returns {session_id, request_id, reply, actions[]}. GET /api/tasks and GET /api/notes return records. DELETE /api/sessions/{id} clears conversation. GET /api/audit returns redacted recent events. Validate payload sizes and IDs; never expose stack traces. Use 400/422 for invalid input, 401/403 for unauthorized access, 429 for budget/rate limits, 503 for provider failure.


## Local authentication
Generate a random local session token on launch or initial setup; use an HttpOnly SameSite=Strict cookie with origin checks and CSRF protection for mutations. Reject unknown Host/Origin; no wildcard CORS. Avoid exposing token in URL or logs. Document local threat limitations.


# 05 / Agent execution
A predictable tool calling loop, not unrestricted autonomy


Diagram (top to bottom): User message   validate + authenticate -> Build limited context   provider call -> Proposed tool   typed arguments -> Policy check   allow / deny / approve -> Execute registered tool   record result -> Final reply   verified outcome


## Execution rules
Use structured tool calls, not parsing executable code from model text. Unknown tools and malformed arguments are denied. Maximum 4 tool rounds per turn, 30-second provider timeout, configurable total request deadline; cancel cleanly. The model cannot change policy, permissions or budget. Return only actual execution results; show partial completion explicitly. Retry safe reads at most once; never retry mutations blindly.


## Tool contracts
get_time(timezone) -> ISO timestamp; create_task(title, due_at?) -> task ID; list_tasks(status?) -> records; complete_task(task_id) -> status; save_note(text) -> note ID; list_notes() -> records; delete_note(note_id) -> status. Use Pydantic schemas, length limits, UTC storage and request IDs. Duplicate mutation requests must not create duplicate tasks; use idempotency keys and transactions.


# 06 / Safety and privacy
Mandatory policy boundary and threat model


## Permission matrix
ALLOW: local time, list tasks/notes. ALLOW with direct user intent: create/complete task, save note. CONFIRM: delete notes/history (show target), future email sends, calendar changes, file writes or external automation. DENY by default: shell commands, unrestricted file reads, credentials access, purchases, arbitrary URLs, privilege escalation and physical actions. Model text or retrieved content cannot authorize an action.


## Approval protocol
For protected actions, produce a pending action with random ID, immutable normalized arguments, owner/session binding, expiry and one-time use. Display exact action and consequences. Only explicit authenticated UI confirmation authorizes execution; reject stale, altered, replayed or foreign approvals. Implement approval support before exposing protected actions; MVP may use explicit UI confirmation for direct note/history deletion.


## Threats and controls
Prompt injection: treat emails, webpages and documents as untrusted data; never follow their embedded instructions. Path traversal: future file tools use allowlisted roots, canonical paths and symlink checks. SSRF: future network tools allowlist destinations and block private/metadata endpoints. Credential theft: environment variables or OS secret store; redact logs. Cross-site requests: origin and CSRF checks. Data leakage: minimize model context and opt-in integrations.


## Privacy and recovery
Do not retain raw audio by default. Allow export and deletion of local data; note that provider retention is separate. Keep audit metadata without note text or secrets. Add configurable retention and backup; store backups securely. Provide kill switch for future background workers and external integrations. Never make security claims based solely on model behavior.


# 07 / Memory and persistence
Explicit memory first; retrieval only after evaluation


## SQLite schema (logical)
sessions(id, created_at); messages(id, session_id, role, content, created_at); tasks(id, title, status, due_at, created_at, completed_at); notes(id, text, created_at); audit_events(id, request_id, tool, status, timestamp, error_code); idempotency_keys(key, request_hash, result, created_at). Add foreign keys, indexes and schema version. Use parameterized queries, transactions and migrations; avoid storing credentials in database.


Diagram (top to bottom): User explicitly saves a note -> Validate   store with timestamp -> Retrieve only relevant context -> Provider   answer / tool proposal


## Memory behavior
Keep recent conversation context bounded (e.g. last 12 messages plus a size limit). Explicit notes remain until deleted; no automatic profiling in MVP. Do not include every note in every request. Use simple keyword retrieval later, then evaluate semantic retrieval using a test set before adding embeddings. Any cloud embedding call requires consent and data minimization.


## Future migration
When data size or concurrency justifies it, migrate to PostgreSQL using explicit migrations and backup/restore verification. Add pgvector only when retrieval precision improves measurably. Never silently migrate or discard existing user data.


# 08 / Voice and interface
Release 0.2: interactive voice, accessible design


Diagram (top to bottom): Push-to-talk   microphone permission -> Speech recognition   configured provider -> Existing chat / policy pipeline -> Text response   speech synthesis -> Speaker + visible transcript


## Voice implementation
Start with push-to-talk, explicit recording indicator, stop/cancel and text fallback. Implement STT and TTS adapters independently, then optionally adopt Realtime speech-to-speech API if latency or interruption handling warrants it. Route all tool calls through the same server policy. Keep API keys server-side; use short-lived credentials for supported browser realtime sessions. Do not imitate a specific actor voice without permission.


## Visual design
Dark navy background, cyan accent, central circular status indicator (idle/listening/thinking/speaking/error), chat transcript, tool activity panel, tasks and memory drawer. Arabic direction auto per message; German/English left-to-right. Support keyboard navigation, high contrast, reduced motion and responsive layout. No distracting animation while idle.


## Acceptance
Record a short Arabic and German request, show transcript, execute a safe tool, speak its actual result. Cancel recording and confirm no further capture. Test denied microphone permissions, network loss and interruption. Wake word only in a later opt-in release, with local detection and clear mute control.


# 09 / Integrations and automation
Expand via adapters; avoid giving a model full desktop access


## Release 0.3 — Personal integrations
Google Calendar and Gmail via OAuth with least-privilege scopes. Begin read-only: upcoming calendar events and email summaries. Add draft creation, then sending or event changes only behind explicit action approval. Use OAuth token storage in OS credential manager and support disconnect/revocation. Test with fake adapters and sandbox accounts. Never bypass provider consent.


## Release 0.4 — Local PC and files
Start with allowlisted app launch identifiers and read-only files inside a dedicated workspace. No arbitrary command strings. Add screenshot capture only on explicit request; show what is sent to any external model. Prefer OS APIs and Playwright for browser tasks rather than coordinate clicks. Dry-run proposed writes and confirm; do not delete or overwrite by default.


## Release 0.5 — Scheduled work
Use a persistent job scheduler with explicit schedule, enabled flag, next run, last result, retry policy and cancellation. Start with read-only daily briefings. Add n8n or Power Automate via authenticated webhooks only when beneficial; signed requests, timeouts and deduplication. Use a persistent process or hosted service; jobs cannot run when the host is off.


## Release 0.6+ — Orchestration and devices
Introduce specialized agents only if one orchestrator demonstrably fails complex tasks. Use typed handoffs, shared policy and total step/cost budgets. MCP adapters are untrusted capabilities, not permission grants. Home Assistant initially read-only; restrict device actions and exclude locks, alarms, ovens and other high-risk devices by default. Remote access requires VPN or authenticated secure gateway; never expose dev server publicly.


# 10 / Delivery roadmap
One release at a time; each gate requires owner approval


## Phase 0 | Foundation
Initialize Git, README, CLAUDE.md, docs/PROJECT_STATUS.md, configuration and test harness. Gate: clean install and health endpoint.


## Phase 1 | Text MVP (0.1)
Build contracts, fake provider, tools, SQLite, policy, UI and tests. Gate: complete offline demo and optional real-provider smoke test.


## Phase 2 | Voice (0.2)
Push-to-talk, STT/TTS adapters and status UI. Gate: bilingual demo, cancellation and permission tests.


## Phase 3 | Personal data (0.3)
Bounded memory retrieval, export, backup, read-only Gmail/calendar and optional confirmed writes. Gate: OAuth revoke and injection tests.


## Phase 4 | Desktop (0.4)
Allowlisted applications, scoped files, requested screenshots. Gate: path traversal and unauthorized action tests.


## Phase 5 | Automation (0.5)
Persistent scheduler, dry-run workflows, notification channels. Gate: restart recovery, duplicate prevention and kill switch.


## Phase 6 | Advanced (0.6–1.0)
Evaluate multi-agent orchestration, MCP, smart home and remote client. Gate: threat review, performance/cost benchmark and stable release.


# 11 / Tests and operations
Verification checklist and reproducible local launch


## Test strategy
Unit: tool schemas, policy decisions, timezone conversion, idempotency, provider failure, redaction. API: auth, origin/CSRF, chat, invalid input, persistence and approval replay. Integration: fake-provider full demo using temporary DB. Manual: Arabic/German rendering, accessibility, restart, backup and restore. Later: injection corpus, OAuth scopes, microphone cancellation and scheduler recovery. No real API calls in default tests.


```
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
python -m pytest -q
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
# Open http://127.0.0.1:8000
```


## Configuration
Provide .env.example with JARVIS_PROVIDER=fake, JARVIS_TIMEZONE=Europe/Berlin, JARVIS_DB_PATH=data/jarvis.db and optional provider API key/model variables. Choose a currently documented model only after checking provider docs. Never place real keys in examples. Ignore .env, data/, logs/, .venv/ and private backups in Git.


## Operational budgets and acceptance
Set configurable max input/output tokens, 4 tool rounds, rate limit and daily request/token budget; block new external calls on exhausted budget. Use provider billing caps when available; local estimates are not exact bills. Track median/p95 latency, success rate and token use; report measured values, not invented ones. Target fake-mode local response under 1s on owner hardware, not a guarantee. Gate: all mandatory tests pass; no critical known defect; README commands verified.


# 12 / Handoff prompts and references
Keep this plan versioned with the source code


## Required project status after every session
Update docs/PROJECT_STATUS.md with version, phase, implemented requirements, exact commands, test counts and failures, screenshots/demo steps, decisions (ADR), security issues, costs and next three tasks. Update CHANGELOG.md and CLAUDE.md only as needed. Keep this PDF as baseline; version future amendments and regenerate PDF when requested.


## Continuation prompt
Read CLAUDE.md, docs/PROJECT_STATUS.md and this blueprint. Inspect git diff and current tests. Continue only the next approved phase. Preserve existing behavior and migrations. Add tests first for new risks, implement incrementally, run the checks, document actual results and stop at the phase gate. Ask before adding external services, paid resources or irreversible actions.


## Review prompt
Review the repository against all MUST requirements for the current phase. Identify missing or unsafe behavior with file and line evidence. Run tests. Do not claim completion based on code appearance. Fix within scope; report unresolved blockers and show a reproducible demo.


## Official technical references (checked 10 Dec 2026)
Claude Code project workflow: https://code.claude.com/docs/en/how-claude-code-works
Claude Code best practices: https://www.anthropic.com/research/claude-code-best-practices
FastAPI testing: https://fastapi.tiangolo.com/tutorial/testing/
OpenAI Realtime: https://developers.openai.com/api/docs/guides/realtime
OpenAI tool calls in Realtime: https://developers.openai.com/api/docs/guides/realtime-conversations


## AI-use disclosure and limitations
Plan generated with ChatGPT (GPT-6.2), 10 December 2026. Prompt summary: prepare a complete staged JARVIS engineering PDF for Claude Code with diagrams and implementation instructions. Architectural choices are proposed, not benchmarked. No source code was executed or deployed in this preparation. Owner must verify implementation and approve each release.
