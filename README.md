# JARVIS - personal desktop assistant (release 0.5.1)

A local-first assistant built incrementally from `JARVIS_Engineering_Blueprint.md`. Runs on `127.0.0.1` with a web
dashboard in **English, German and Arabic (RTL)**. One Python process, SQLite, no Docker, no GPU; the default
**light** profile is tuned for a 16 GB laptop with an older 4-core CPU.

**Status: not production-ready.** 0.5 is a reliability and safety release: it makes tasks finish honestly, survive
crashes without repeating side effects, stop for real, and refuse unsafe code execution. Windows-specific parts and
real AI models have not been run in the build environment - see [docs/PROJECT_STATUS.md](docs/PROJECT_STATUS.md)
and [docs/AUDIT_RESPONSE.md](docs/AUDIT_RESPONSE.md). 0.5.1 corrects four findings of an independent review of 0.5.0
(operation-level completion, deliverable validation, crash-recovery binding, worker memory limit) without adding
features: [docs/REVIEW_0_5_1.md](docs/REVIEW_0_5_1.md). Next step: real Windows testing.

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
powershell -ExecutionPolicy Bypass -File .\install.ps1     # no admin rights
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
.venv\Scripts\python scripts\windows_acceptance.py   # real Windows checks W-01 ... W-16 (asks before acting)
.venv\Scripts\python scripts\acceptance.py           # automated acceptance AC-01 ... AC-47 (install with -Dev)
```
Pushing the repository to GitHub runs `.github/workflows/ci.yml` on Windows (install, tests, start/stop,
database, diagnostics). Manual checks: [docs/ACCEPTANCE.md](docs/ACCEPTANCE.md) (MAN-01 ... MAN-20).

## Documentation
| Topic | File |
|---|---|
| User guide | [docs/USER_GUIDE.md](docs/USER_GUIDE.md) |
| Status and evidence per capability | [docs/PROJECT_STATUS.md](docs/PROJECT_STATUS.md), [docs/TEST_REPORT.md](docs/TEST_REPORT.md) |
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
