# Development roadmap and traceable backlog

Source: "JARVIS - Advanced Personal AI Assistant Master Development Specification" (received 2026-12-11).
Owner decision 2026-12-11: implement **one release checkpoint at a time** - v0.6.0 now, then stop for review.
Owner decision 2026-12-12: v0.7.0 (integrations, MCP/plugins, desktop, documents, workflows, Windows diagnostics)
on a separate branch, v0.6.0 kept immutable, a v0.6.1 hotfix path for Windows; **stop at v0.7.0, no v0.8.0**. The
feature freeze set after 0.5.1 is lifted for v0.6.0 only; later checkpoints need the owner's go-ahead, ideally based on
real Windows results.

Status values (spec section 61): **Real** verified with real execution · **Partial** implemented and partially
verified · **Sim** verified using simulation · **Cred** requires external credentials · **Win** requires manual
Windows verification · **Blocked** blocked by environmental restrictions · **None** not implemented.
"Baseline" = state at v0.5.1. "v0.6.0" = state at the v0.6.0 release (2026-12-11); per-feature detail and evidence in
[FEATURE_MATRIX.md](FEATURE_MATRIX.md).

| Spec § | Requirement | Release | Baseline (0.5.1) | v0.6.0 |
|---|---|---|---|---|
| 1-2 | Mission, development rules | all | rules already in CLAUDE.md; kept | kept |
| 3 | Hardware detection engine | **0.6.0** | partial: psutil status (CPU/RAM/disk), no GPU/battery/display/audio | Real (Linux) · Win (Windows probes) |
| 4 | Six operating modes (Eco, Light, Hybrid, Power, Private, Auto) | **0.6.0** | partial: profiles light/standard | Real; Auto Sim; GPU use None |
| 5 | Runtime mode configuration, custom profiles, comparison | **0.6.0** | None | Real (custom profiles, comparison, thresholds); spending limits per mode None |
| 6 | Real-time voice: PTT, wake word, hands-free, VAD, streaming, barge-in, devices | **0.6.0** | partial: push-to-talk, browser TTS | Partial: hands-free, VAD, wake word, barge-in, devices, mute (synthetic speech; real mic Win); streaming STT None |
| 7 | Multilingual voice AR/DE/EN, auto-detect, mixed language | **0.6.0** | partial: AR/DE/EN STT, detection | Partial: activation phrases AR/DE/EN; mixed language = Whisper per utterance |
| 8 | Voice provider architecture + measurements | **0.6.0** | partial: STT adapters (browser, local Whisper, Gemini) | Partial: TTS adapters (browser, eSpeak, Windows), metrics; GPU STT None |
| 9 | Screen awareness engine | **0.6.0** | partial: capture, OCR, UIA tree, locate, redaction | Partial: monitor/window targets, description, error dialogs, comparison, change detection (capture Sim) |
| 10 | Context-aware desktop assistance (guidance without control) | **0.6.0** (describe/compare/error) | partial: analyze_screenshot | Partial: describe/compare/errors local; visual highlighting None |
| 11 | Action-observation-verification loop for desktop control | 0.6.0 (existing loop kept) / 0.7.0 | partial: verified actions, STOP, dialogs | unchanged (0.3-0.5 loop) |
| 12 | Screen privacy | **0.6.0** | partial: redaction, retention, no cloud without consent | Partial: exclusion list, sensitive regions, privacy indicators (capture Sim) |
| 13-15 | Personal knowledge engine, context restoration, memory manager | 0.8.0 | partial: memories, notes, tasks | - (later release) |
| 16 | Document knowledge base | 0.8.0 | partial: index, watch, citations, OCR fallback | - (later release) |
| 17 | Multilingual semantic retrieval (real model) | 0.8.0 | tooling ready; real model **Blocked** here | - (later release) |
| 18 | Professional artifact generation | 0.8.0 | partial: PDF/DOCX/CSV/MD, validation (0.5.1) | - (later release) |
| 19 | Application integration framework (VS Code, Git, MS, Google, n8n, SAP) | 0.7.0 | None (git read-only, browser) | - (later release) |
| 20 | Plugin architecture | 0.7.0 | None | - (later release) |
| 21 | Model Context Protocol | 0.7.0 | None | - (later release) |
| 22-25 | Provider independence, capability routing, failure handling, cost management | 0.8.0 | partial: Gemini/OpenAI/Ollama/fake, daily budget, failures | - (later release) |
| 26-28 | Skills engine, learning from workflows, visual workflow builder | 0.8.0 / 0.9.0 | None | - (later release) |
| 29-32 | Scheduler, event bus, proactive assistant, notifications | 0.9.0 | partial: folder watcher | - (later release) |
| 33-36 | Project understanding, controlled coding, VS Code, self-diagnostics | 0.7.0 / 0.9.0 | partial: analysis, diffs, diagnostics zip | - (later release) |
| 37 | Native Windows experience (tray, hotkey, popup, notifications) | **0.6.0** | None (STOP overlay, hotkey in app) | Sim · Win: tray, hotkeys; Real: quick window; notifications, autostart None |
| 38-39 | Dashboard, transparent task execution | 0.6.0 (mode/resources/voice) + later | partial: dashboard, timeline, reports | Real: mode bar, privacy badge, resources, voice controls, screen panel |
| 40-42 | Remote access, PWA, distributed compute | 0.10.0 | None | - (later release) |
| 43 | Centralized policy gateway | all | partial: policy engine, scopes, approvals, audit | - (later release) |
| 44 | Autonomy levels 0-4 | 0.7.0 | None (approvals per scope) | - (later release) |
| 45 | Sensitive action protection | all | partial: approvals, hash-bound parameters, TTL | - (later release) |
| 46 | Prompt-injection protection | all | partial: untrusted wrapping, adversarial tests | - (later release) |
| 47 | Credentials and privacy (OS credential store) | 0.7.0 | partial: .env only, redaction | - (later release) |
| 48 | Safe execution and cancellation | all | Real (0.5/0.5.1, Linux) | - (later release) |
| 49 | Backup and recovery | 0.10.0 | None | - (later release) |
| 50-52 | Resource manager, performance targets, adaptive performance | **0.6.0** (foundation) | partial: light profile, lazy loading, measurements | Sim: pressure handling; Real: Light measurements, lazy loading |
| 53-55 | Windows installation, first-run wizard, safe updates | 0.6.0 (wizard: mode step) / 0.10.0 | partial: install.ps1, setup page | Real: setup mode step; install.ps1 -HandsFree untested (Win) |
| 56-58 | Testing, Windows CI, 18 acceptance scenarios | all | partial: CI written (never run) | scenarios 1, 3, 11, 12, 13, 15 documented (ACCEPTANCE.md); CI never run |
| 59-62 | Architecture docs, roadmap, definition of done, deliverables | all | partial | 0.6 architecture, ADR 0023-0025, feature matrix |

## v0.6.0 result
Released 2026-12-11 (tag v0.6.0). Automated: 670 passed / 2 skipped, AC-01 ... AC-59, UI 39/39, DB 4/4, clean clone
verified. Not executed: anything on Windows, real microphone/speakers, real Whisper model, GPU (MAN-21 ... MAN-28,
W-17 ... W-22). Development stops here for the owner's review; v0.7.0 needs the owner's go-ahead.

## v0.6.0 scope (Interaction and Hardware Awareness)
Implement and test here: hardware detection (§3), six modes and custom profiles (§4-5), private-mode egress
enforcement (§4 Mode 5, scenario 12), resource-manager foundation (§50-52, scenario 15), voice pipeline extensions
(§6-8), screen awareness and screen privacy (§9-10, §12), optional desktop shell (§37), dashboard controls (§38).

Not in v0.6.0 (later checkpoints): integrations, plugins, MCP (0.7); memory engine, routing, skills, document
generation upgrades (0.8); scheduler, workflows (0.9); remote access, backups, updates (0.10).

Known environment limits for v0.6.0: no Windows, no microphone or speaker, no GPU, no display other than a virtual
X server, model downloads from Hugging Face blocked. Everything that depends on these is built behind an interface,
tested with simulated inputs where possible, and listed for manual Windows verification.


## v0.7.0 result (2026-12-13)
| Requirement (owner's v0.7.0 brief) | Status | Evidence |
|---|---|---|
| Integration layer: connector interface, REST, webhooks, OAuth 2.0, API keys, secure credential storage | Sim (OAuth/connectors) · Real (webhooks in, HTTP client rules) · Win (Credential Manager) | AC-61, AC-63 |
| Health checks, retries, rate limits, timeouts, structured errors | Real (against imitations) | `test_v7_integrations` |
| MCP client, configurable MCP servers | Real (official SDK 2.3.0 interop, stdio + HTTP) · Win | AC-64 |
| Plugins: discovery, install, activate, deactivate, remove; explicit permissions; no bypass | Real (Linux) · Win | AC-64, AC-67 |
| Gmail, Calendar, Drive, Outlook, Teams, OneDrive, GitHub, n8n, REST, webhooks, SAP, Power Platform | Sim + Cred (no live account) | AC-62, MAN-30 |
| Windows app discovery; open/close/switch apps; keyboard/mouse with permissions; accessibility first | Sim · Win | AC-66, MAN-33 |
| Browser automation with restricted permissions | unchanged from 0.3 (Real with Playwright on Linux) | earlier ACs |
| Multi-step desktop workflows with previews; STOP | Sim · Win | AC-66 |
| Documents: formats, OCR, comparison, summarization, semantic search, references, incremental index, limits | unchanged from 0.3/0.4 (Real) | earlier ACs |
| Create/modify documents only in authorized folders, originals kept, change previews | Real | AC-66 |
| Workflow engine: planning, dependencies, sequential/parallel, persistent queue, cancel, recovery, schedules, triggers, logs, approvals, loop prevention, budgets, untrusted data | Real (automated) | AC-65 |
| Windows diagnostics and repair; v0.6.1 hotfix path | Real (Linux) · Win | AC-60 (v0.6.1) |
| Modes incl. Private for integrations, plugins, MCP; resource management under load | Real (automated) · Win | AC-67 |
| Fresh install and upgrade from v0.6.0 | Real (Linux) · Win | `test_v7_upgrade`, TEST_REPORT |

Not started: everything after v0.7.0 in this backlog (v0.8.0+). Next decisions should follow the owner's Windows
results.
