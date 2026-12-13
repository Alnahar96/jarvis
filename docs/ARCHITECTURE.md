# Architecture (0.7.0)

A local modular monolith: one Python process (FastAPI + uvicorn) bound to `127.0.0.1`, SQLite (WAL) for all state,
a static ES-module UI, optional helper processes (the isolated document-parsing worker, Tesseract, Playwright/Edge,
the test runner when enabled, the STOP overlay). No Docker, no vector database, no GPU. Background threads: re-indexing
of folders marked "watch", the resource sampler (0.6, at the mode's interval), and - only when enabled - the tray and
hotkey threads, an owner-started screen watch and a wake-word stream. The 0.6 additions are described in
"0.6.0 additions" at the end; the diagrams above it are unchanged from 0.5.

## Components
```mermaid
flowchart LR
  UI["Browser UI<br/>chat · timeline · files · computer · permissions · STOP"] -- "cookie + CSRF, 127.0.0.1" --> API
  subgraph Server["JARVIS process"]
    API["main.py + api_v3.py<br/>security middleware"] --> ORCH["orchestrator.py<br/>router · plan · bounded loops"]
    ORCH --> AGENTS["agents/<br/>11 agents, tool allow-lists"]
    ORCH --> ENGINE["engine.py<br/>checkpoints · resume · report"]
    ORCH --> POLICY["policy.py + permissions/<br/>scopes · per-tool rules · guards · approvals"]
    POLICY --> TOOLS["tools/<br/>103 typed tools"]
    TOOLS --> HUB["hub.py ServiceHub"]
    HUB --> FILES["files/<br/>extract · ocr · index (RRF) · embeddings · watcher · analysis · manage · generate"]
    HUB --> DESK["desktop/<br/>engine · windows · mock · system · overlay"]
    HUB --> VIS["vision/screen.py<br/>capture · OCR · redaction · retention"]
    HUB --> WEB["web/<br/>fetch · search · research · browser"]
    HUB --> DEV["dev/<br/>sandbox · git · logs"]
    HUB --> RUNS["runs.py<br/>state machine + timeline"]
    HUB --> STOP["permissions/cancel.py<br/>tokens + emergency stop"]
    HUB --> INT["integrations/ (0.7)<br/>connectors · HTTP client · OAuth · credentials · webhooks"]
    HUB --> EXT["extensions/ (0.7)<br/>MCP client · server review · plugins"]
    HUB --> WF["workflows/ (0.7)<br/>task graphs · triggers · approvals · budgets"]
    ORCH --> PROV["providers/<br/>fake · gemini · openai · ollama"]
    ORCH --> MEM["memory/"]
    API --> VOICE["voice/"]
  end
  FILES --> DB[("SQLite v8")]
  WF --> DB
  INT -- "HTTPS, per-connector host allowlist, egress gate" --> SVC["Google · Microsoft Graph · GitHub · REST · SAP · Power Platform"]
  INT -- "Windows Credential Manager / keyring" --> CRED["OS credential store"]
  EXT -- "stdio / Streamable HTTP, minimal env" --> MCP["MCP server processes and plugins"]
  RUNS --> DB
  PROV -- "HTTPS, budgeted" --> CLOUD["Gemini / OpenAI API"]
  PROV -- "HTTP localhost" --> OLLAMA["Ollama (optional, local)"]
  WEB -- "HTTPS, public hosts only" --> NET["search API · public pages"]
  DESK -- "user32 / UI Automation" --> OS["Windows desktop"]
  DEV -- "subprocess, limits" --> SBX["sandbox copy"]
  FILES -- "path guard" --> FOLDERS["authorized folders"]
```

## A task with tools, an approval and the continuation (0.4 execution engine)
```mermaid
sequenceDiagram
  participant U as Owner (UI)
  participant A as API
  participant O as Orchestrator / engine
  participant M as Model (Gemini / Ollama / OpenAI / offline grammar)
  participant P as Policy (scopes, per-tool rules)
  participant T as Tool (worker thread)
  participant R as Runs (state, timeline, engine_json)
  U->>A: POST /api/chat
  A->>R: run = pending
  A->>O: run_turn(run_id, cancel token)
  O->>R: planning (route, memories, plan); checkpoint
  loop rounds (≤10 per request, ≤40 per run, budgets for calls/tokens/time)
    O->>M: request (agent tools + update_plan, engine rules and notes, untrusted data wrapped)
    M-->>O: tool calls (or final answer)
    O->>R: checkpoint "in flight" (restart safety)
    loop each call (≤4 per round, ≤25 actions per run)
      O->>P: evaluate + loop protection (no repeated failed / identical mutating calls)
      alt allowed
        O->>T: execute (timeout, cancel token, path guard)
        T-->>O: result {verified, artifacts}
      else needs approval
        O->>R: approval_requested (preview)
      else denied
        O->>R: denied (reason)
      end
    end
    O->>R: round recorded, checkpoint
    alt approval pending
      O-->>A: stop: awaiting_approval (model is NOT asked again yet)
    end
  end
  A-->>U: reply, run state
  U->>A: Confirm / Reject (or "approve all for this task")
  A->>T: execute exact approved arguments (plan hash re-checked); result stored with the approval
  A->>O: continue_after_decision(run)
  O->>R: replace "waiting" results by real results (approved/rejected/expired), resumed
  O->>M: continue the same conversation (thought signatures preserved)
  M-->>O: next steps ... final answer
  O->>R: completed / failed + report (actions, verified, artifacts, approvals, limits)
  A-->>U: continuation reply + "Files: ..."
```

Pause (owner, request deadline, step or call limit) checkpoints the run as `paused`; **Continue** in the timeline
resumes it. After an application restart, runs that were executing become `paused (interrupted)`; calls that were
running at that moment are reported to the model as `interrupted_unknown_outcome`, so nothing is silently repeated.

## Run state machine
```mermaid
stateDiagram-v2
  [*] --> pending
  pending --> planning
  planning --> executing
  executing --> verifying
  verifying --> executing
  executing --> awaiting_approval
  awaiting_approval --> executing: decision (auto-continue)
  executing --> paused: pause / deadline / limit / restart
  awaiting_approval --> paused
  paused --> executing: Continue
  executing --> completed: outcome COMPLETED (checked)
  executing --> failed: outcome PARTIALLY_COMPLETED / FAILED / BLOCKED / UNKNOWN_OUTCOME
  executing --> stopping: STOP / cancel (requested)
  awaiting_approval --> stopping
  paused --> stopping
  stopping --> cancelled: every worker really ended (confirmed)
  completed --> [*]
  failed --> [*]
  cancelled --> [*]
```

The lifecycle state says whether a run is still going; the separate **outcome** (0.5, `app/outcome.py`) says
whether the owner's objective was achieved. It is decided from evidence JARVIS checks itself: deliverables named in
the request or declared in the plan (authorized folder, exists, format, written by this run according to the effect
log), structured acceptance criteria, explicit commands, open plan steps and unresolved failures, rejections or
expiries. Uncertain effects give UNKNOWN_OUTCOME; owner/permission gates give BLOCKED.

## Execution lifecycle (0.5, `app/execution.py`)
```mermaid
sequenceDiagram
  participant E as Engine (run_loop)
  participant J as OperationJournal (SQLite)
  participant W as WorkerRegistry (thread)
  participant G as perform() effect gate
  participant D as Disk / desktop / browser
  E->>J: checkpoint round with op_ids (runs.engine_json)
  E->>J: operations: op started
  E->>W: run tool (OpContext: op_id, token, revoked)
  W->>G: perform(kind, intent, fn)
  G->>G: refuse if cancellation requested (log "blocked")
  G->>J: effect_log: intent (target, expected SHA-256, previous SHA-256)
  G->>D: one atomic step (rename / send2trash / input)
  G->>J: effect_log: done
  W-->>E: result
  E->>J: operations: succeeded (DB tools: same transaction as their change)
  Note over E,J: crash anywhere: at startup every "started" operation is reconciled against the disk (done /<br/>not_done / partial / unknown); interrupted approvals get their real outcome; repeating anything<br/>uncertain needs a fresh approval
```
- **Cancel / STOP** - phase 1 (requested): tokens cancelled, OpContexts revoked (the gate refuses new effects),
  registered child processes killed (tree). Phase 2 (confirmed): the worker thread has ended and its processes are
  reaped; only then `stopping -> cancelled`. A worker that outlives `JARVIS_CANCEL_GRACE_S` is reported as still
  running (`/api/workers`).
- **Hard cancellation** - work that can block in third-party code runs in `python -m app.isolated_worker` (document
  parsing; JSON-lines protocol, memory cap, idle exit); test runs are separate processes too. Both are killed for real.

## Knowledge system (0.4)
```mermaid
flowchart LR
  F[Authorized folders] -->|scan on demand / watcher every 300 s for 'watch' folders| X[Extraction + OCR]
  X --> C[Chunks with page/slide/sheet refs]
  C --> FTS[(FTS5 BM25)]
  C --> H[(local hashing vectors)]
  C -->|optional JARVIS_EMBEDDINGS=local| D[(multilingual vectors - fastembed/ONNX)]
  Q[Query + model translations also_queries] --> R{Reciprocal rank fusion}
  FTS --> R
  H --> R
  D --> R
  N[file names] --> R
  R --> S[Hits with path, page, snippet, match types incl. cross_language]
```

## What leaves the machine (data flow)
```mermaid
flowchart TB
  subgraph Local["Stays on the laptop"]
    D1["documents in folders NOT shared with cloud AI"]
    D2["screenshots (redacted copies, retention 24 h)"]
    D3["file index, journal, audit, runs"]
    D4["credentials, browser passwords, protected files (never read)"]
    D5["sandbox copies (deleted after each run)"]
    D6["run checkpoints (engine_json), reports, document vectors (0.4)"]
    D7["prompts to a local Ollama model (0.4, local URL)"]
  end
  subgraph Gated["Leaves only with your authorization"]
    G1["excerpts from folders marked 'cloud AI may read'"] --> AI["active cloud model"]
    G2["screen text / screenshot / clipboard: per-action approval (EXTERNAL_DATA_TRANSFER)"] --> AI
    G3["memories marked shareable"] --> AI
    G4["search queries (configured service)"] --> S["search API (Wikipedia / Google via Gemini / Brave / SearXNG)"]
    G5["HTTP GET of public pages and PDFs (URL from you, search results or page links; owner domain lists)"] --> W["public websites"]
    G6["optional contact in the User-Agent (JARVIS_WEB_CONTACT)"] --> S
    G7["one-time model download for multilingual search (JARVIS_EMBEDDINGS=local)"] --> HF["Hugging Face (download only)"]
  end
  AI -. "every outbound tool result passes redact_secrets()" .- G1
```

## Key design points
- **The model proposes, the server decides** (unchanged since 0.1). 0.3 adds owner-set scopes, an automation STOP
  latch, untrusted-content escalation and per-tool guards — all in `policy.evaluate` (see [PERMISSIONS.md](PERMISSIONS.md)).
- **Runs** (0.4: resumable): every chat turn is a run with states `pending → planning → executing ⇄ verifying →
  awaiting_approval / paused / completed / failed / cancelled`, a timeline (`run_events`) and a checkpoint
  (`runs.engine_json`). A run is *completed* only when tool results say so; all-denied or all-failed runs end as
  *failed* (`Orchestrator.finalize`). See ADR 0015.
- **Tools outside transactions** (ADR 0011): file, desktop, browser and sandbox tools run in worker threads with a
  timeout and a child cancel token, so STOP and the UI stay responsive and SQLite is never locked for long.
- **Virtual paths** (ADR 0012): tools see `<label>/<relative path>`; `permissions/paths.py` resolves them and rejects
  traversal, links leaving a folder, device names, alternate streams and protected files.
- **Local first**: extraction, OCR, search, summaries, issue scans, redaction and error parsing are deterministic and
  local; the model gets compact results, never whole documents (budget `JARVIS_DOC_CONTEXT_MAX_CHARS`).
- **Platform split**: `desktop/base.py` defines the interface; `windows.py` (ctypes + pywinauto) is the real backend,
  `mock.py` the simulation used by tests and demos.

## 0.5.1 additions
| Module | Purpose |
|---|---|
| `app/opident.py` | Operation identity: tool + normalized arguments + resources it is about / may change (PathGuard-resolved paths, URLs, windows, records, desktop/browser channels). Used for outcome matching and recovery binding (ADR 0022). |
| `app/files/validate.py` | Structural format validation of deliverables (PDF, DOCX/XLSX/PPTX packages, JSON, ZIP, text), run in the isolated worker. |
| `OperationJournal.writes_of / open_uncertain / rereconcile / settle` | Resources of an uncertain operation (stored identity + effect log + channel), re-reconciliation, settlement by an approved later operation (`operations.resolved_by`). |
| `Orchestrator._uncertain_guard` | Before every changing call: overlapping unsettled uncertain operations -> reconcile again, otherwise fresh approval (`uncertain_repeat` / `uncertain_resource` / `uncertain_desktop`). |

Schema v7: `operations.identity`, `operations.resources_json`, `operations.resolved_by`, `pending_actions.reason`.

## Module map (new in 0.5)
| Module | Purpose |
|---|---|
| `app/execution.py` | operations journal, effect log + reconciliation, effect gate, worker registry, process runner, fault injection (tests) |
| `app/isolated_worker.py` | child process for hard-cancellable work (JSON lines) |
| `app/outcome.py` | objective-level outcome assessment |
| `app/api_setup.py`, `app/static/setup.*` | browser setup page |
| `app/diagnose.py` | sanitized diagnostics zip |
| `app/config.py` (`PROFILES`, `feature_*`) | light/standard profiles, optional features |
| `tests/e2e_harness.py` | real-process test harness and Ollama-API model server |
| `scripts/db_check.py`, `measure.py`, `verify_embeddings.py`, `embedding_model.py` | database, performance, retrieval benchmark, offline model |
| `.github/workflows/ci.yml` | Windows/Linux CI, optional embeddings job |

## Module map (new in 0.4)
| Module | Purpose |
|---|---|
| `app/engine.py` | persisted engine state (EngineState/LoopState), round (de)serialization, artifacts, final report |
| `app/orchestrator.py` | `run_turn` → `drive` → `run_loop`; `resume`, `continue_after_decision`, `finalize` |
| `app/tools/engine_tools.py` | `update_plan` (plan/replan bookkeeping, no side effects) |
| `app/files/embeddings.py` | optional dense multilingual embeddings (fastembed) |
| `app/files/watcher.py` | background re-indexing of watched folders (polling, time-budgeted) |
| `app/web/meta.py` | publication dates, retrieval-based source checks |
| `app/providers/ollama.py` | optional local model provider |
| `app/permissions/scopes.py` | `ToolPermissionStore` (per-tool rules) |
| `app/setup.py`, `app/diagnose.py` | first-run wizard, diagnostics without secrets |
| `install.ps1`, `start.ps1`, `stop.ps1`, `configure.ps1`, `diagnose.ps1` | Windows setup and operation |
| `scripts/windows_acceptance.py`, `scripts/ui_check.py` | real Windows checks, browser UI checks |

## Module map (new in 0.3)
| Module | Purpose |
|---|---|
| `permissions/scopes.py` | 11 scopes, owner modes, decision helper |
| `permissions/paths.py` | authorized folders store, path guard, protected names |
| `permissions/cancel.py` | cancel tokens, emergency stop + hooks |
| `runs.py` | run state machine, timeline, plans |
| `hub.py` | ServiceHub wiring, managed folders (`uploads`, `jarvis-output`) |
| `untrusted.py` | `<data>` wrapping, injection signals, secret redaction |
| `files/*` | extraction, OCR, index/search, analysis, code intelligence, file operations, archives, generation |
| `desktop/*` | interface, Windows backend, simulation, engine, system monitor, overlay |
| `vision/screen.py` | capture, OCR, redaction, UI lookup, retention |
| `web/*` | safe fetcher, search services, research pipeline, Playwright controller |
| `dev/*` | sandbox runner, read-only git, log/traceback analysis |
| `tools/{file,dev,desktop,web}_tools.py`, `tools/common.py` | tool specs (args, permission, scopes, previews) |
| `api_v3.py` | dashboard endpoints |
| `static/dashboard.js` | dashboard UI |

Architecture of the subsystems in detail: [FILE_INTELLIGENCE.md](FILE_INTELLIGENCE.md), [COMPUTER_CONTROL.md](COMPUTER_CONTROL.md),
[SECURITY.md](SECURITY.md). Earlier layers: [PROVIDERS.md](PROVIDERS.md), [MEMORY.md](MEMORY.md),
[VOICE.md](VOICE.md), [AGENTS.md](AGENTS.md).

## 0.6.0 additions

### Components added
```mermaid
flowchart LR
  UI["Browser UI<br/>mode bar · hands-free · mute · screen panel · quick window"] -- "HTTP: cookie + CSRF" --> API["api_v6.py"]
  UI -- "WebSocket 16 kHz PCM<br/>loopback + cookie + CSRF + origin" --> WAKE["voice/wakeword.py<br/>onnxruntime"]
  TRAY["desktop/shell.py<br/>tray · hotkeys (threads)"] --> ACT["ShellActions"]
  API --> MODES["modes.py<br/>ModeManager"]
  ACT --> MODES
  ACT --> STOPALL["emergency_stop_all()"]
  API --> STOPALL
  MODES --> GUARD["privacy.py<br/>EgressGuard"]
  MODES --> RES["resources.py<br/>ResourceManager"]
  MODES --> WATCHER["files/watcher.py"]
  MODES --> VOICE["voice/service.py"]
  RES --> HW["hardware.py<br/>HardwareDetector"]
  RES --> WATCHER
  GUARD --> PROV["providers (GatedProvider)"]
  GUARD --> WEB["web: fetch · search · browser · download"]
  GUARD --> VOICE
  API --> VIS["vision/screen.py + watch.py"]
  VOICE --> TTS["voice/tts.py · espeak.py"]
```

### Egress gate (ADR 0023)
Every outbound call asks the `EgressGuard` at the moment it is made, with a *kind* (`cloud_ai`, `web`,
`external_audio`, `cloud_vision`, `model_download`, `network_check`). Providers are wrapped in a `GatedProvider`
whose network methods check the gate; display methods do not, so the UI still shows what is configured. The
orchestrator hides tools whose kind is blocked and refuses them before policy/approval; a blocked call in a running
task pauses the run with reason `private_mode`.

### Voice processing (ADR 0024)
```mermaid
sequenceDiagram
  participant Mic as Microphone
  participant W as AudioWorklet (browser)
  participant HF as HandsFree (handsfree.js)
  participant S as JARVIS server
  Mic->>W: echo cancellation + noise suppression (getUserMedia)
  W->>HF: 20 ms blocks, 16 kHz PCM16 + loudness
  alt waiting for "Hey JARVIS"
    HF->>S: PCM over WebSocket /api/voice/wake
    S-->>HF: {"wake": true, score}
  end
  HF->>HF: VAD (minimum-statistics noise floor), pre-roll, end-of-speech timer
  HF->>S: POST /api/voice/transcribe?handsfree=true (WAV, local Whisper only)
  S-->>HF: text (+ activation-phrase match)
  HF->>S: POST /api/chat
  S-->>HF: reply
  HF->>S: POST /api/voice/speak per sentence (eSpeak / Windows) or browser speechSynthesis
  Note over HF: talking during playback stops it (barge-in), interrupt_ms recorded
```

### Screen understanding
`ScreenVision.grab()` resolves the target (active window, named window, monitor, region, all screens) to a box in
virtual-screen coordinates, captures it, and **masks first**: owner-defined sensitive regions and visible windows of
excluded apps are blacked out before anything reads the image. `capture()` then runs OCR, UI Automation and
redaction on the masked image, stores it only if retention allows, keeps a small grayscale copy in memory for
`compare()`, and returns a structured, local description (`describe_result`: window, UI element groups, text
preview, errors from `screen_errors`, open dialogs). `ScreenWatch` repeats `grab()` at an interval in memory only and
compares consecutive frames (`compare_frames`: grid difference on thumbnails, changed regions, text added/removed,
new errors).

### Resource management
```mermaid
flowchart LR
  T["sampler thread<br/>interval = mode"] --> S["HardwareDetector.sample()<br/>CPU · RAM · swap · battery"]
  S --> C{"classify<br/>normal / elevated / critical"}
  C -- elevated/critical --> A["RunSlots capacity 1<br/>pause watcher (pause_on_pressure)<br/>notice"]
  C -- critical --> U["unloaders: local Ollama model"]
  C -- normal --> R["mode capacity, resume watcher"]
  T --> I["idle checks: Whisper, embedding model<br/>(model_idle_unload_s)"]
  T --> AU["ModeManager.evaluate_auto (Auto only, 300 s dwell)"]
  REQ["chat / resume"] --> SL["RunSlots.slot(timeout = JARVIS_QUEUE_WAIT_S)"] -- "full -> 503 busy" --> X["refused before starting"]
```

### Desktop shell (ADR 0025)
`DesktopShell` starts in the server's lifespan: `Tray` (pystray, optional) and `Hotkeys` (`RegisterHotKey` thread on
Windows). Both call `ShellActions`, which uses the same objects as the HTTP API (mode manager, voice mute,
`emergency_stop_all`). The menu is a pure data model (`build_menu`) converted to pystray objects by an adapter.

### Module map (new in 0.6)
| Module | Purpose |
|---|---|
| `app/hardware.py` | hardware profile (source + certainty per item), cheap resource samples, Ollama probe (loopback) |
| `app/modes.py` | `ResourcePolicy`, `PrivacyPolicy`, built-in modes, custom profiles, `ModeManager` (apply, Auto) |
| `app/privacy.py` | `EgressGuard`, kinds, `require()` |
| `app/resources.py` | `ResourceManager`, `RunSlots`, Ollama unloader |
| `app/api_v6.py` | modes, system/hardware/resources, voice mute/metrics/speak, wake WebSocket, screen monitors/privacy/compare/watch, desktop status |
| `app/voice/wakeword.py`, `scripts/wakeword_model.py` | wake-word inference (onnxruntime), activation phrases, pinned model download |
| `app/voice/espeak.py`, `app/voice/tts.py` | eSpeak NG binding, Windows voices, sentence splitting |
| `app/vision/watch.py` | owner-started screen watch |
| `app/desktop/shell.py` | tray, hotkeys, quick-window launcher, shared actions |
| `app/static/handsfree.js`, `audio-worklet.js` | capture, VAD, hands-free controller, sentence-wise speaker |
| `app/static/system.js`, `quick.html/.js` | mode bar, System dialog, quick window |
| `tests/js/handsfree.test.mjs` | Node tests of the browser voice logic |

Schema unchanged (v7); mode state, base privacy, custom profiles, screen privacy and the microphone mute are stored
in the existing settings store.


## 0.7.0 components
- **Integrations** (`app/integrations/`): `base.py` (connector interface: typed actions with kind
  read/write/send/delete and previews), `http.py` (shared client: host allowlist, manual redirects, egress kind
  `integrations`, retries only for safe requests, `Retry-After`, token-bucket rate limits, timeouts, size caps,
  error mapping with secret redaction), `oauth.py` (authorization code + PKCE, single-use state, refresh),
  `credentials.py` (Windows Credential Manager / keyring / memory; redaction registry), `manager.py` (configuration,
  status, calls with slots that follow the resource manager, audit, inbound webhooks), `generic.py` (REST, outgoing
  webhooks), `services/` (Google, Microsoft Graph, GitHub, n8n, SAP OData, Power Platform). Tools:
  `integration_tools.py`. ADR 0027.
- **Extensions** (`app/extensions/`): `mcp_client.py` (stdio and Streamable HTTP client), `manager.py` (servers,
  tool review with hashes, processes, Private mode, network sandbox, plugins). Tool: `external_tools.py`. ADR 0026.
- **Workflows** (`app/workflows/`): `model.py` (validated definitions), `engine.py` (persistent queue in SQLite,
  scheduler thread, dispatch through `policy.evaluate` and `tools.executor.execute_tool`, recovery),
  `agent_runner.py` (agent tasks as normal runs on the server's event loop). Tools: `workflow_tools.py`.
- **Desktop/documents**: `desktop/discovery.py` (Start Menu `.lnk`, App Paths, Store apps), `close_window` and
  `desktop_sequence` in `tools/desktop_tools.py`, `tools/document_edit_tools.py`.
- **Cross-cutting**: privacy kinds `integrations` and `external_processes`; scopes INTEGRATION_READ,
  INTEGRATION_WRITE, EXTERNAL_TOOLS; resource manager `parallel_capacity()` + listeners; mode listeners (Private
  mode stops MCP servers); STOP hooks `external` and `workflows`; migration v8.

```mermaid
flowchart LR
  T["trigger: manual · schedule · webhook · folder"] --> Q[("workflow_runs / workflow_tasks")]
  Q --> D["dispatcher (tick): ready tasks, parallel limit = min(definition, mode)"]
  D --> P{"policy.evaluate<br/>+ tainted data?"}
  P -- "deny" --> F["task failed"]
  P -- "confirm / tainted" --> A["waiting for the owner"] --> D
  P -- "allow" --> X["execute_tool (idempotency key wf:run:task)"] --> Q
  R["restart"] --> REC["recover: reads resume, external writes wait for the owner"] --> Q
```
