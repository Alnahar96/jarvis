# Development roadmap and traceable backlog

Source: "JARVIS - Advanced Personal AI Assistant Master Development Specification" (received 2026-12-11).
Owner decision 2026-12-11: implement **one release checkpoint at a time** - v0.6.0 now, then stop for review. The
feature freeze set after 0.5.1 is lifted for v0.6.0 only; later checkpoints need the owner's go-ahead, ideally based on
real Windows results.

Status values (spec section 61): **Real** verified with real execution · **Partial** implemented and partially
verified · **Sim** verified using simulation · **Cred** requires external credentials · **Win** requires manual
Windows verification · **Blocked** blocked by environmental restrictions · **None** not implemented.
"Baseline" = state at v0.5.1. The v0.6.0 column is filled at release (see the feature matrix in
[FEATURE_MATRIX.md](FEATURE_MATRIX.md)).

| Spec § | Requirement | Release | Baseline (0.5.1) |
|---|---|---|---|
| 1-2 | Mission, development rules | all | rules already in CLAUDE.md; kept |
| 3 | Hardware detection engine | **0.6.0** | partial: psutil status (CPU/RAM/disk), no GPU/battery/display/audio |
| 4 | Six operating modes (Eco, Light, Hybrid, Power, Private, Auto) | **0.6.0** | partial: profiles light/standard |
| 5 | Runtime mode configuration, custom profiles, comparison | **0.6.0** | None |
| 6 | Real-time voice: PTT, wake word, hands-free, VAD, streaming, barge-in, devices | **0.6.0** | partial: push-to-talk, browser TTS |
| 7 | Multilingual voice AR/DE/EN, auto-detect, mixed language | **0.6.0** | partial: AR/DE/EN STT, detection |
| 8 | Voice provider architecture + measurements | **0.6.0** | partial: STT adapters (browser, local Whisper, Gemini) |
| 9 | Screen awareness engine | **0.6.0** | partial: capture, OCR, UIA tree, locate, redaction |
| 10 | Context-aware desktop assistance (guidance without control) | **0.6.0** (describe/compare/error) | partial: analyze_screenshot |
| 11 | Action-observation-verification loop for desktop control | 0.6.0 (existing loop kept) / 0.7.0 | partial: verified actions, STOP, dialogs |
| 12 | Screen privacy | **0.6.0** | partial: redaction, retention, no cloud without consent |
| 13-15 | Personal knowledge engine, context restoration, memory manager | 0.8.0 | partial: memories, notes, tasks |
| 16 | Document knowledge base | 0.8.0 | partial: index, watch, citations, OCR fallback |
| 17 | Multilingual semantic retrieval (real model) | 0.8.0 | tooling ready; real model **Blocked** here |
| 18 | Professional artifact generation | 0.8.0 | partial: PDF/DOCX/CSV/MD, validation (0.5.1) |
| 19 | Application integration framework (VS Code, Git, MS, Google, n8n, SAP) | 0.7.0 | None (git read-only, browser) |
| 20 | Plugin architecture | 0.7.0 | None |
| 21 | Model Context Protocol | 0.7.0 | None |
| 22-25 | Provider independence, capability routing, failure handling, cost management | 0.8.0 | partial: Gemini/OpenAI/Ollama/fake, daily budget, failures |
| 26-28 | Skills engine, learning from workflows, visual workflow builder | 0.8.0 / 0.9.0 | None |
| 29-32 | Scheduler, event bus, proactive assistant, notifications | 0.9.0 | partial: folder watcher |
| 33-36 | Project understanding, controlled coding, VS Code, self-diagnostics | 0.7.0 / 0.9.0 | partial: analysis, diffs, diagnostics zip |
| 37 | Native Windows experience (tray, hotkey, popup, notifications) | **0.6.0** | None (STOP overlay, hotkey in app) |
| 38-39 | Dashboard, transparent task execution | 0.6.0 (mode/resources/voice) + later | partial: dashboard, timeline, reports |
| 40-42 | Remote access, PWA, distributed compute | 0.10.0 | None |
| 43 | Centralized policy gateway | all | partial: policy engine, scopes, approvals, audit |
| 44 | Autonomy levels 0-4 | 0.7.0 | None (approvals per scope) |
| 45 | Sensitive action protection | all | partial: approvals, hash-bound parameters, TTL |
| 46 | Prompt-injection protection | all | partial: untrusted wrapping, adversarial tests |
| 47 | Credentials and privacy (OS credential store) | 0.7.0 | partial: .env only, redaction |
| 48 | Safe execution and cancellation | all | Real (0.5/0.5.1, Linux) |
| 49 | Backup and recovery | 0.10.0 | None |
| 50-52 | Resource manager, performance targets, adaptive performance | **0.6.0** (foundation) | partial: light profile, lazy loading, measurements |
| 53-55 | Windows installation, first-run wizard, safe updates | 0.6.0 (wizard: mode step) / 0.10.0 | partial: install.ps1, setup page |
| 56-58 | Testing, Windows CI, 18 acceptance scenarios | all | partial: CI written (never run) |
| 59-62 | Architecture docs, roadmap, definition of done, deliverables | all | partial |

## v0.6.0 scope (Interaction and Hardware Awareness)
Implement and test here: hardware detection (§3), six modes and custom profiles (§4-5), private-mode egress
enforcement (§4 Mode 5, scenario 12), resource-manager foundation (§50-52, scenario 15), voice pipeline extensions
(§6-8), screen awareness and screen privacy (§9-10, §12), optional desktop shell (§37), dashboard controls (§38).

Not in v0.6.0 (later checkpoints): integrations, plugins, MCP (0.7); memory engine, routing, skills, document
generation upgrades (0.8); scheduler, workflows (0.9); remote access, backups, updates (0.10).

Known environment limits for v0.6.0: no Windows, no microphone or speaker, no GPU, no display other than a virtual
X server, model downloads from Hugging Face blocked. Everything that depends on these is built behind an interface,
tested with simulated inputs where possible, and listed for manual Windows verification.
