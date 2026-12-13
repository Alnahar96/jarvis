# JARVIS - personal desktop assistant (release 0.7.0)

A local-first assistant built incrementally from `JARVIS_Engineering_Blueprint.md`. Runs on `127.0.0.1` with a web
dashboard in **English, German and Arabic (RTL)**. One Python process, SQLite, no Docker, no GPU needed; the default
**Light** mode is tuned for a 16 GB laptop with an older 4-core CPU, and five other operating modes scale down
(Eco) or up (Hybrid, Power) or keep everything on the computer (Private).

**Status: not production-ready.** 0.5 is a reliability and safety release: it makes tasks finish honestly, survive
crashes without repeating side effects, stop for real, and refuse unsafe code execution. Windows-specific parts and
real AI models have not been run in the build environment - see [docs/PROJECT_STATUS.md](docs/PROJECT_STATUS.md)
and [docs/AUDIT_RESPONSE.md](docs/AUDIT_RESPONSE.md). 0.5.1 corrects four findings of an independent review of 0.5.0
(operation-level completion, deliverable validation, crash-recovery binding, worker memory limit):
[docs/REVIEW_0_5_1.md](docs/REVIEW_0_5_1.md). **0.6.0** is the first checkpoint of the master specification:
operating modes, hardware detection, hands-free voice, screen awareness, tray/hotkeys/quick window and resource
management - what is verified, simulated or untested per feature: [docs/FEATURE_MATRIX.md](docs/FEATURE_MATRIX.md).
**0.7.0** adds connected services, MCP servers and plugins, a workflow engine, more desktop control and document
editing - every connector is **tested against imitations only, none live with a real account**; see
[docs/INTEGRATIONS.md](docs/INTEGRATIONS.md). Next step: real Windows testing (nothing has run on Windows yet).

- **Operating modes** (0.6): Eco, Light, Hybrid, Power, **Private** (nothing leaves the computer - enforced at every
  outbound call) and Auto, plus custom profiles; modes never change permissions. Hardware detection with source and
  certainty; under memory/CPU/battery pressure JARVIS pauses background work and limits new tasks, never interrupting
  a running one. [docs/OPERATING_MODES.md](docs/OPERATING_MODES.md)
- **Voice** (0.6): hands-free conversation with end-of-speech detection and interrupting, local "Hey JARVIS", Arabic
  and German activation phrases, offline speech output, global microphone mute. Hands-free never uses cloud speech
  recognition. Tested with synthetic speech only - [docs/VOICE_SETUP.md](docs/VOICE_SETUP.md)
- **Screen** (0.6): capture a monitor or window, local error/dialog recognition, screenshot comparison, an
  owner-started screen watch; password managers, apps you exclude and regions you mark are blacked out before
  anything reads them.
- **Desktop** (0.6): tray icon, Ctrl+Alt+J quick window, Ctrl+Alt+M mute, Ctrl+Alt+End STOP (Windows, untested).
- **Integrations** (0.7): Gmail, Google Calendar, Drive, Outlook, Teams, OneDrive, GitHub, n8n, any REST API,
  webhooks in and out, SAP OData, Power Automate, Dataverse. Off until you set each one up; secrets in the Windows
  Credential Manager; reading asks first by default, sending/creating/deleting always shows a preview and asks.
  Not yet verified with real accounts. [docs/INTEGRATIONS.md](docs/INTEGRATIONS.md)
- **MCP servers and plugins** (0.7): tools of programs you add are reviewed one by one, each use asks by default,
  answers are treated as untrusted; STOP and Private mode stop them. They run with your user rights - install only
  what you trust. [docs/EXTENSIONS.md](docs/EXTENSIONS.md)
- **Workflows** (0.7): tasks in order or in parallel, run by hand, on a schedule, from a webhook or when files
  arrive; approvals, budgets, recovery after a restart. [docs/WORKFLOWS.md](docs/WORKFLOWS.md)
- **Desktop and documents** (0.7): app suggestions from the Start Menu and Store, closing windows politely,
  multi-step desktop sequences approved once; editing documents (text, Markdown, CSV, code, Word) with a diff
  preview, originals kept.
- **Doctor** (0.6.1): `.\doctor.ps1` checks the installation (packages, drivers, microphones, ports, database, ...),
  `-Repair` previews every fix before applying it, `-Export` writes a sanitized debug package for VS Code; unhandled
  errors leave redacted crash reports in `data\crash`. [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md)

- **AI providers (optional):** Google Gemini (free tier), a local model through Ollama (free, nothing leaves the PC)
  or OpenAI (billed, off by default). EUR 0 per month by default; never an automatic switch to a paid provider.
  Without any of them JARVIS works offline with fixed commands.
- **Tasks with a checked outcome** (0.5): plan, act, ask you when needed, continue after your approval, pause and
  continue, survive restarts. At the end JARVIS *checks* the result itself - requested files exist, are the right
  format and were written by this task, plan criteria hold - and says **completed, partially completed, not
  achieved, blocked, cancelled or not verifiable**. The model's wording never decides.
- **Crash-safe actions** (0.5): every action has a durable record and every file change is logged before it happens
  and done atomically. After a crash JARVIS checks the disk: finished changes are not repeated, unfinished ones are
  reported, and anything uncertain needs your fresh approval before it is tried again.
- **Stop means stopped** (0.5): STOP/cancel first blocks every further change, then waits until running work has
  really ended (document parsing and test runs are separate processes that are killed); until then the task shows
  "stopping".
- **Personal knowledge:** index folders you authorize; search by name, keywords and character similarity;
  summaries with page references; tables, deadlines, comparisons; OCR. Cross-language search (Arabic <-> German)
  needs the optional multilingual model - **not yet verified**, see [docs/EMBEDDINGS.md](docs/EMBEDDINGS.md).
- **File management:** copy, move, rename, organize, duplicates, ZIP, PDF/DOCX/CSV - previews first, confirmation
  for overwrites and deletions, recycle bin, journal with undo.
- **Computer control** (Windows, untested on Windows so far): allowlisted apps, windows, UI Automation, menus,
  dialogs, Explorer, keyboard/mouse, clipboard - off until you enable it, every input approved, emergency STOP.
- **Web research and browser:** free Wikipedia search or Gemini grounding, SSRF-safe fetching, cited sources,
  PDF/DOCX reports with clickable links, controlled browser with its own profile.
- **Developer tools:** project and log analysis, read-only git, proposed changes as diffs. Running project tests is
  **off by default** (no OS sandbox exists for untrusted code); it can be enabled only for folders you mark as your
  own trusted code, and is labelled "not isolated".

## Quick start (Windows)
```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1     # no admin rights; add -Voice -HandsFree for voice
powershell -ExecutionPolicy Bypass -File .\start.ps1       # opens the setup page the first time
powershell -ExecutionPolicy Bypass -File .\stop.ps1
```
The **setup page** (http://127.0.0.1:8000/setup) asks for the AI (Gemini key, Ollama model or none), tests your
microphone in the browser, lets you add folders and checks desktop control. Keys are typed there - never into a
chat - and stored only in your private `.env`. `diagnose.ps1` (or the setup page) creates a diagnostic zip without
keys, names, paths or document contents. Details: [docs/WINDOWS_SETUP.md](docs/WINDOWS_SETUP.md), usage:
[docs/USER_GUIDE.md](docs/USER_GUIDE.md).

Developers / other systems: `python3.12 -m venv .venv`, `.venv/bin/pip install -e ".[dev,browser]" -c
constraints.txt`, `.venv/bin/python -m pytest -q`, `.venv/bin/python -m app`.

## Verify
```powershell
.venv\Scripts\python scripts\windows_acceptance.py   # real Windows checks W-01 ... W-22 (asks before acting)
.venv\Scripts\python scripts\acceptance.py           # automated acceptance AC-01 ... AC-59 (install with -Dev)
```
Pushing the repository to GitHub runs `.github/workflows/ci.yml` on Windows (install, tests, start/stop,
database, diagnostics). Manual checks: [docs/ACCEPTANCE.md](docs/ACCEPTANCE.md) (MAN-01 ... MAN-28).

## Documentation
| Topic | File |
|---|---|
| User guide | [docs/USER_GUIDE.md](docs/USER_GUIDE.md) |
| Status and evidence per capability | [docs/PROJECT_STATUS.md](docs/PROJECT_STATUS.md), [docs/FEATURE_MATRIX.md](docs/FEATURE_MATRIX.md), [docs/TEST_REPORT.md](docs/TEST_REPORT.md) |
| Operating modes, hardware, voice setup (0.6) | [docs/OPERATING_MODES.md](docs/OPERATING_MODES.md), [docs/HARDWARE_REQUIREMENTS.md](docs/HARDWARE_REQUIREMENTS.md), [docs/VOICE_SETUP.md](docs/VOICE_SETUP.md) |
| Specification backlog and release plan | [docs/DEVELOPMENT_ROADMAP.md](docs/DEVELOPMENT_ROADMAP.md) |
| Audit findings and 0.5 requirements: what was done, evidence, limits | [docs/AUDIT_RESPONSE.md](docs/AUDIT_RESPONSE.md) |
| 0.5.1 review findings: root causes, evidence on the 0.5.0 code, limits | [docs/REVIEW_0_5_1.md](docs/REVIEW_0_5_1.md) |
| Architecture | [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) |
| Security and privacy (incl. remaining limits) / threat model | [docs/SECURITY.md](docs/SECURITY.md), [docs/THREAT_MODEL.md](docs/THREAT_MODEL.md) |
| Permissions, agents and tools | [docs/PERMISSIONS.md](docs/PERMISSIONS.md), [docs/AGENTS.md](docs/AGENTS.md) |
| Windows setup, CI | [docs/WINDOWS_SETUP.md](docs/WINDOWS_SETUP.md) |
| Performance and light mode | [docs/PERFORMANCE.md](docs/PERFORMANCE.md) |
| Multilingual retrieval (status, benchmark, offline model) | [docs/EMBEDDINGS.md](docs/EMBEDDINGS.md) |
| Files / computer control / providers / voice / memory | [docs/FILE_INTELLIGENCE.md](docs/FILE_INTELLIGENCE.md), [docs/COMPUTER_CONTROL.md](docs/COMPUTER_CONTROL.md), [docs/PROVIDERS.md](docs/PROVIDERS.md), [docs/VOICE.md](docs/VOICE.md), [docs/MEMORY.md](docs/MEMORY.md) |
| Troubleshooting / operations | [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md), [docs/RUNBOOK.md](docs/RUNBOOK.md) |
| Known limitations | [docs/LIMITATIONS.md](docs/LIMITATIONS.md) |
| Changelog / ADRs | [docs/CHANGELOG.md](docs/CHANGELOG.md), [docs/adr/](docs/adr/) |

## Project layout
```
app/              FastAPI app, orchestrator + execution engine, outcome assessment, execution lifecycle
                  (operations, effect log, workers, isolated worker), agents, policy, approvals, runs, providers,
                  memory, voice, setup page API, diagnostics
app/permissions/  scopes, authorized folders + path guard, cancellation / emergency stop
app/files/        extraction (isolated), OCR, index, analysis, file manager, archives, document generation
app/desktop/      computer control engine, Windows backend (loaded on first use), simulation backend, overlay
app/vision/       screenshots, OCR, redaction, retention
app/web/          SSRF-safe fetcher, search services, research, controlled browser
app/dev/          code execution (off by default), git (read-only), log analysis
app/tools/        tool definitions used by the agents
tests/            unit, integration and real-process E2E tests (tests/e2e_harness.py), opt-in live tests (-m live)
scripts/          acceptance, ui_check, windows_acceptance, db_check, measure, verify_embeddings, embedding_model
*.ps1             install, start, stop, configure, diagnose (Windows)
.github/workflows CI: Windows, Linux, optional embeddings benchmark
```
