# Architecture (0.3)

A local modular monolith: one Python process (FastAPI + uvicorn) bound to `127.0.0.1`, SQLite (WAL) for all state,
a static ES-module UI, optional helper processes (Tesseract, Playwright/Edge, the sandboxed test runner, the STOP
overlay). No Docker, no vector database, no GPU, no background jobs.

## Components
```mermaid
flowchart LR
  UI["Browser UI<br/>chat · timeline · files · computer · permissions · STOP"] -- "cookie + CSRF, 127.0.0.1" --> API
  subgraph Server["JARVIS process"]
    API["main.py + api_v3.py<br/>security middleware"] --> ORCH["orchestrator.py<br/>router · plan · bounded loops"]
    ORCH --> AGENTS["agents/<br/>11 agents, tool allow-lists"]
    ORCH --> POLICY["policy.py + permissions/<br/>scopes · guards · approvals"]
    POLICY --> TOOLS["tools/<br/>83 typed tools"]
    TOOLS --> HUB["hub.py ServiceHub"]
    HUB --> FILES["files/<br/>extract · ocr · index · analysis · code · manage · archive · generate"]
    HUB --> DESK["desktop/<br/>engine · windows · mock · system · overlay"]
    HUB --> VIS["vision/screen.py<br/>capture · OCR · redaction · retention"]
    HUB --> WEB["web/<br/>fetch · search · research · browser"]
    HUB --> DEV["dev/<br/>sandbox · git · logs"]
    HUB --> RUNS["runs.py<br/>state machine + timeline"]
    HUB --> STOP["permissions/cancel.py<br/>tokens + emergency stop"]
    ORCH --> PROV["providers/<br/>fake · gemini · openai"]
    ORCH --> MEM["memory/"]
    API --> VOICE["voice/"]
  end
  FILES --> DB[("SQLite v4")]
  RUNS --> DB
  PROV -- "HTTPS, budgeted" --> CLOUD["Gemini / OpenAI API"]
  WEB -- "HTTPS, public hosts only" --> NET["search API · public pages"]
  DESK -- "user32 / UI Automation" --> OS["Windows desktop"]
  DEV -- "subprocess, limits" --> SBX["sandbox copy"]
  FILES -- "path guard" --> FOLDERS["authorized folders"]
```

## A request with tools and an approval
```mermaid
sequenceDiagram
  participant U as Owner (UI)
  participant A as API
  participant O as Orchestrator
  participant M as Model (Gemini/fake)
  participant P as Policy + scopes
  participant T as Tool (worker thread)
  participant R as Runs/timeline
  U->>A: POST /api/chat
  A->>R: run = pending
  A->>O: run_turn(run_id, cancel token)
  O->>R: planning (route, memories, plan)
  O->>M: request (agent's tools only, untrusted data wrapped)
  M-->>O: tool calls
  loop each call (≤4 per round, ≤6 rounds, ≤25 per task)
    O->>P: evaluate(tool, args, scopes, stop, untrusted?)
    alt allowed
      O->>T: execute (timeout, cancel token, path guard)
      T-->>O: result {verified: true/false/null}
      O->>R: tool + verify events
    else needs approval
      O->>R: approval_requested (preview stored)
    else denied
      O->>R: tool denied (reason)
    end
  end
  O->>M: results (secrets redacted for cloud models)
  M-->>O: reply text
  A->>R: completed / awaiting_approval / failed / cancelled
  U->>A: Confirm (one approval or "approve all for this task")
  A->>T: execute exact approved arguments (plan hash re-checked)
  A->>R: verify → completed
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
  end
  subgraph Gated["Leaves only with your authorization"]
    G1["excerpts from folders marked 'cloud AI may read'"] --> AI["active cloud model"]
    G2["screen text / screenshot / clipboard: per-action approval (EXTERNAL_DATA_TRANSFER)"] --> AI
    G3["memories marked shareable"] --> AI
    G4["search queries (configured service)"] --> S["search API (Wikipedia / Google via Gemini / Brave / SearXNG)"]
    G5["HTTP GET of public pages (URL from you, search results or page links)"] --> W["public websites"]
  end
  AI -. "every outbound tool result passes redact_secrets()" .- G1
```

## Key design points
- **The model proposes, the server decides** (unchanged since 0.1). 0.3 adds owner-set scopes, an automation STOP
  latch, untrusted-content escalation and per-tool guards — all in `policy.evaluate` (see [PERMISSIONS.md](PERMISSIONS.md)).
- **Runs**: every chat turn is a run with states `pending → planning → executing ⇄ verifying →
  awaiting_approval / completed / failed / cancelled` and a timeline (`run_events`). A run is *completed* only when
  tool results say so; all-denied or all-failed turns end as *failed* (`main._finish_run`).
- **Tools outside transactions** (ADR 0011): file, desktop, browser and sandbox tools run in worker threads with a
  timeout and a child cancel token, so STOP and the UI stay responsive and SQLite is never locked for long.
- **Virtual paths** (ADR 0012): tools see `<label>/<relative path>`; `permissions/paths.py` resolves them and rejects
  traversal, links leaving a folder, device names, alternate streams and protected files.
- **Local first**: extraction, OCR, search, summaries, issue scans, redaction and error parsing are deterministic and
  local; the model gets compact results, never whole documents (budget `JARVIS_DOC_CONTEXT_MAX_CHARS`).
- **Platform split**: `desktop/base.py` defines the interface; `windows.py` (ctypes + pywinauto) is the real backend,
  `mock.py` the simulation used by tests and demos.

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
[SECURITY_PRIVACY.md](SECURITY_PRIVACY.md). Earlier layers: [PROVIDERS.md](PROVIDERS.md), [MEMORY.md](MEMORY.md),
[VOICE.md](VOICE.md), [AGENTS.md](AGENTS.md).
