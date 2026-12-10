# Architecture — JARVIS 0.2

Modular monolith: one Python process (FastAPI on uvicorn, single worker) on `127.0.0.1`, SQLite, and a
plain HTML/CSS/JS UI. No Docker, no vector database, no GPU, no background workers.

## Component diagram

```mermaid
flowchart TB
  subgraph Browser["Browser (Chrome / Edge) — 127.0.0.1 only"]
    UI["UI: chat · voice controls · settings · memory manager · agent/usage/audit panels (EN/DE/AR, RTL)"]
    WS["Web Speech API<br/>STT (on-device or vendor cloud)<br/>speechSynthesis TTS"]
    REC["MediaRecorder → 16 kHz WAV encoder"]
  end
  subgraph Server["JARVIS process (FastAPI)"]
    SEC["Security middleware<br/>loopback · Host/Origin · cookie · CSRF · body limits"]
    API["HTTP API"]
    ORCH["Orchestrator agent<br/>route → memories → delegate (≤3, sequential) → combine"]
    AG["Agents: Personal Assistant · Memory · Research · Study · Developer<br/>(bounded tool loop, ≤4 rounds each)"]
    POL["Policy: permission matrix + guards<br/>+ agent tool allow-lists"]
    APR["Approvals (one-time, expiring, session-bound)"]
    TOOLS["Typed tools: time · tasks · notes · memory"]
    MEM["Memory service<br/>FTS5 + local hashing embeddings · ranking · consent · retention"]
    VOICE["Voice service<br/>WAV validation · local Whisper (optional) · Gemini STT (opt-in)"]
    PM["Provider manager<br/>fake · Gemini · OpenAI · paid-usage gate · no failover"]
    BUD["Budgets & usage<br/>rate limit · daily requests/tokens/cost · token+cost log"]
    AUD["Audit log (metadata only) + log redaction"]
  end
  DB[("SQLite (WAL)<br/>tasks · notes · memories(+FTS5) · messages · approvals<br/>audit · usage · settings")]
  GEM["Google Gemini API (HTTPS, optional)"]
  OAI["OpenAI API (HTTPS, optional, billed)"]
  UI --> SEC --> API
  REC --> SEC
  API --> ORCH --> AG --> POL --> TOOLS --> DB
  POL --> APR --> DB
  ORCH --> MEM --> DB
  API --> VOICE
  AG --> PM
  ORCH --> PM
  VOICE --> PM
  PM --> BUD --> DB
  PM -. "only when configured" .-> GEM
  PM -. "only when paid usage is enabled" .-> OAI
  API --> AUD --> DB
```

## Request lifecycle (one chat turn)

```mermaid
sequenceDiagram
  autonumber
  participant U as User (voice or text)
  participant B as Browser
  participant S as Security + API
  participant O as Orchestrator
  participant M as Memory
  participant A as Agent (bounded loop)
  participant P as Provider (fake/Gemini/OpenAI)
  participant T as Policy + Tools
  U->>B: push-to-talk / type
  B->>B: STT (on-device / vendor cloud) or WAV upload to /api/voice/transcribe
  B->>S: POST /api/chat (cookie, CSRF, Origin, Idempotency-Key)
  S->>O: validated message (+ input_mode, language override)
  O->>O: route (rules; optional model routing)
  O->>M: retrieve authorized memories (bounded, injection-filtered)
  loop up to 3 subtasks, sequential
    O->>A: AgentRequest (task, tools allow-list, memory block)
    loop ≤ 4 tool rounds, ≤ 12 model calls per turn
      A->>P: messages + tools (+ budget/rate checks)
      P-->>A: proposed tool calls (structured)
      A->>T: validate args → permission → execute / pending approval / deny
      T-->>A: actual results
    end
    A-->>O: AgentResult
  end
  O->>M: record task/episodic memories
  O-->>B: reply + actions + agents + memories_used + request_id
  B->>B: speechSynthesis (if enabled)
```

Text fallback (no Mermaid renderer): Browser → security middleware → API → Orchestrator (route, memories)
→ Agent loop (Provider proposes → Policy decides → Tools execute) → combine → audit → Browser (+ TTS).

## Key decisions
| ADR | Decision |
|---|---|
| 0001 | Modular monolith: FastAPI + SQLite + plain JS |
| 0002 | Deterministic fake provider with command grammar for offline use and tests |
| 0003 | Local auth: per-launch cookie + CSRF + Origin/Host + loopback |
| 0004 | Approvals, idempotency, partial results |
| 0005 | (superseded by 0006) real provider deferred |
| 0006 | Provider policy: Gemini preferred, OpenAI optional, paid usage off by default, no automatic failover, stdlib HTTPS |
| 0007 | Memory: SQLite + FTS5 + local hashing embeddings; consent and authorization flags |
| 0008 | Agents: rules router by default, sequential bounded delegation, no recursion |
| 0009 | Voice: browser-first (on-device preferred), WAV upload for server engines, no continuous listening |

## Database (schema v3, `PRAGMA user_version`)
| Table | Purpose |
|---|---|
| sessions, messages | conversation history (`messages.source`: user/voice/fake/gemini/system) |
| tasks, notes | user data (notes are mirrored into `memories` via `note_id`, ON DELETE CASCADE) |
| memories, memories_fts | memory records + FTS5 index (triggers keep it in sync) |
| pending_actions | approvals (args hash, expiry, one-time status) |
| idempotency_keys | chat responses and tool mutations (same transaction as the change) |
| audit_events | metadata-only audit (event, tool, agent, status, provider, external, count, error code) |
| usage_daily, usage_events | budgets and per-call token/cost records |
| app_settings | runtime UI choices (provider/model, voice, languages) — never secrets |

Migrations: v1 (0.1), v2 (settings/usage/audit columns), v3 (memories; existing notes migrated, not shared).

## Module map
```
app/
  main.py           routes, error handling, wiring          security.py   guards, cookie, CSRF
  orchestrator.py   orchestrator agent + bounded loop        policy.py     permission matrix + guards
  agents/           definitions (permissions, contracts), router
  providers/        base protocol, fake, gemini, openai, http (retries), manager, policy, pricing, schema
  memory/           text normalization, embeddings, sensitivity, store (SQL), service
  voice/            audio validation, STT engines, service
  tools/            registry, executor, time, tasks, notes, history, memory_tools
  approvals.py budget.py audit.py sessions.py settings_store.py prompts.py i18n.py replies.py db.py
  static/           index.html, style.css, main.js, api.js, voice.js, i18n.js
```
