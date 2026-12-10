# JARVIS — personal desktop assistant (release 0.4)

A local-first assistant built incrementally from `JARVIS_Engineering_Blueprint.md`. Runs on `127.0.0.1`
with a web dashboard in **English, German and Arabic (RTL)**. Lightweight: one Python process, SQLite, no Docker,
no GPU.

- **AI providers (optional):** Google Gemini (preferred, free tier), a local model through Ollama (free, nothing
  leaves the PC) or OpenAI (billed, off by default). EUR 0 per month by default, no automatic switching to paid
  providers. Without any of them it runs offline with fixed commands.
- **Tasks that finish** (0.4): a resumable execution engine - plan, act, ask you when needed, **continue by itself
  after your approval**, pause/continue, survive restarts, stop runaway loops, and end with a report of what was
  really done and which files were created.
- **Voice, memory, agents** (0.2): push-to-talk, consent-based memory, orchestrator with specialised agents.
- **Personal knowledge** (0.3/0.4): index folders you authorize (optionally watched for changes); hybrid search
  by name, keywords and meaning, across Arabic/German/English;
  summaries with page references; tables, deadlines, comparisons; OCR for scans and images (Arabic/German/English);
  code and repository analysis.
- **File management** (0.3): copy, move, rename, organize, duplicates, ZIP, PDF/DOCX/CSV generation —
  previews first, confirmation for overwrites and deletions, recycle bin, journal with undo.
- **Computer control** (Windows): launch allowlisted apps, windows, UI Automation, menus, dialogs, Explorer,
  keyboard/mouse, volume, clipboard, system resources — off by default, every input approved, visible indicator,
  **emergency STOP**.
- **Screen vision** (0.3): on-request screenshots with OCR, error detection, redaction, retention; cloud analysis
  only after approval.
- **Web research and browser** (0.3/0.4): free Wikipedia search (or Gemini grounding), SSRF-safe fetching,
  public PDFs, cited sources with URL, publication date and retrieval time, reports as PDF/DOCX with clickable
  links, controlled browser with its own profile; forms are never submitted without approval.
- **Developer agent** (0.3): project analysis, log/traceback analysis, git status/diff (read-only), proposed
  changes as diffs, approved test runs in an isolated, resource-limited copy.

Every action runs as a **task** with states and a timeline. Permissions are enforced in code (11 scopes, per-folder
access); content from files, pages and the screen is treated as untrusted. JARVIS reports an action as done only
when a tool result confirms it.

## Quick start (Windows)
```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1     # no admin rights; asks a few setup questions
powershell -ExecutionPolicy Bypass -File .\start.ps1       # opens http://127.0.0.1:8000
powershell -ExecutionPolicy Bypass -File .\stop.ps1
```
`configure.ps1` changes provider/key/folder later, `diagnose.ps1` writes a report without secrets. Then
**Files → Add folder**. Details: [docs/WINDOWS_SETUP.md](docs/WINDOWS_SETUP.md); how to use it:
[docs/USER_GUIDE.md](docs/USER_GUIDE.md). Never paste API keys into a chat; an AI subscription (Gemini app,
ChatGPT Plus) does **not** include API access.

Developers / other systems: `python3.12 -m venv .venv`, `.venv/bin/pip install -e ".[dev,browser]" -c
constraints.txt`, `.venv/bin/python -m pytest -q`, `.venv/bin/python -m app`.

## Verify
```powershell
.venv\Scripts\python scripts\windows_acceptance.py   # real Windows checks, asks before every action
.venv\Scripts\python scripts\acceptance.py           # automated acceptance checklist + live demo (install with -Dev)
```
Manual checks: [docs/ACCEPTANCE.md](docs/ACCEPTANCE.md) (MAN-01 … MAN-17). Honest status of every capability:
[docs/PROJECT_STATUS.md](docs/PROJECT_STATUS.md) and [docs/TEST_REPORT.md](docs/TEST_REPORT.md).

## Documentation
| Topic | File |
|---|---|
| User guide | [docs/USER_GUIDE.md](docs/USER_GUIDE.md) |
| Status, verification labels, next steps | [docs/PROJECT_STATUS.md](docs/PROJECT_STATUS.md) |
| Architecture (component, sequence, data-flow diagrams) | [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) |
| Permission scopes, agent and tool matrix | [docs/PERMISSIONS.md](docs/PERMISSIONS.md) |
| File intelligence and management | [docs/FILE_INTELLIGENCE.md](docs/FILE_INTELLIGENCE.md) |
| Computer control, screen vision | [docs/COMPUTER_CONTROL.md](docs/COMPUTER_CONTROL.md) |
| Security and privacy (incl. remaining limits) | [docs/SECURITY.md](docs/SECURITY.md) |
| Threat model | [docs/THREAT_MODEL.md](docs/THREAT_MODEL.md) |
| Agents | [docs/AGENTS.md](docs/AGENTS.md) |
| AI providers / voice / memory | [docs/PROVIDERS.md](docs/PROVIDERS.md), [docs/VOICE.md](docs/VOICE.md), [docs/MEMORY.md](docs/MEMORY.md) |
| Windows setup | [docs/WINDOWS_SETUP.md](docs/WINDOWS_SETUP.md) |
| Troubleshooting | [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md) |
| Acceptance checklist / test report | [docs/ACCEPTANCE.md](docs/ACCEPTANCE.md), [docs/TEST_REPORT.md](docs/TEST_REPORT.md) |
| Known limitations | [docs/LIMITATIONS.md](docs/LIMITATIONS.md) |
| Operations (data, backups, STOP) | [docs/RUNBOOK.md](docs/RUNBOOK.md) |
| Offline commands | [docs/COMMAND_GRAMMAR.md](docs/COMMAND_GRAMMAR.md) |
| Changelog / ADRs | [docs/CHANGELOG.md](docs/CHANGELOG.md), [docs/adr/](docs/adr/) |

## Project layout
```
app/          FastAPI app, orchestrator + execution engine, agents, policy, approvals, runs, providers, memory,
              voice, setup wizard, diagnostics
app/permissions/  scopes, authorized folders + path guard, cancellation / emergency stop
app/files/    extraction, OCR, index, analysis, code analysis, file manager, archives, document generation
app/desktop/  computer control engine, Windows backend, simulation backend, overlay, system monitor
app/vision/   screenshots, OCR, redaction, retention
app/web/      SSRF-safe fetcher, search services, research, controlled browser
app/dev/      sandbox, git (read-only), log analysis
app/tools/    tool definitions (88) used by the agents
tests/        offline tests (mocked providers, simulated desktop), opt-in live tests (-m live)
scripts/      check_env.py, demo.py, acceptance.py, ui_check.py, windows_acceptance.py
*.ps1         install, start, stop, configure, diagnose (Windows)
```
