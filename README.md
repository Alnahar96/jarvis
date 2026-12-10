# JARVIS — personal assistant (release 0.3)

A local-first assistant built incrementally from `JARVIS_Engineering_Blueprint.md`. Runs on `127.0.0.1`
with a web dashboard in **English, German and Arabic (RTL)**. Lightweight: one Python process, SQLite, no Docker,
no GPU.

- **AI providers (optional):** Google Gemini (preferred, free tier) or OpenAI (billed, off by default). EUR 0 per
  month by default, no automatic switching to paid providers. Without keys it runs offline with a fake provider.
- **Voice, memory, agents** (0.2): push-to-talk, consent-based memory, orchestrator with specialised agents.
- **File intelligence** (0.3): index folders you authorize; search by name, extension, content and meaning;
  summaries with page references; tables, deadlines, comparisons; OCR for scans and images (Arabic/German/English);
  code and repository analysis.
- **File management** (0.3): copy, move, rename, organize, duplicates, ZIP, PDF/DOCX/CSV generation —
  previews first, confirmation for overwrites and deletions, recycle bin, journal with undo.
- **Computer control** (0.3, Windows): launch allowlisted apps, windows, UI Automation, keyboard/mouse, volume,
  clipboard, system resources — off by default, every input approved, visible indicator, **emergency STOP**.
- **Screen vision** (0.3): on-request screenshots with OCR, error detection, redaction, retention; cloud analysis
  only after approval.
- **Web research and browser** (0.3): free Wikipedia search (or Gemini grounding), SSRF-safe fetching, cited
  sources with URL and retrieval time, controlled browser with its own profile; forms are never submitted
  without approval.
- **Developer agent** (0.3): project analysis, log/traceback analysis, git status/diff (read-only), proposed
  changes as diffs, approved test runs in an isolated, resource-limited copy.

Every action runs as a **task** with states and a timeline. Permissions are enforced in code (11 scopes, per-folder
access); content from files, pages and the screen is treated as untrusted. JARVIS reports an action as done only
when a tool result confirms it.

## Quick start (Windows PowerShell)
```powershell
cd jarvis
py -3.12 scripts\check_env.py
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev,browser,windows]" -c constraints.txt
.venv\Scripts\python -m pytest -q                 # offline, no API key needed
.venv\Scripts\python -m app                       # open http://127.0.0.1:8000
```
Then **Files → Add folder** (start with a test folder, read-only). Optional: Tesseract OCR with German and Arabic
(see [docs/WINDOWS.md](docs/WINDOWS.md)). Type `help` (`hilfe`, `مساعدة`) for the offline commands.

### Use Gemini (free tier)
Create a key in Google AI Studio, copy `.env.example` to `.env`, set `JARVIS_GEMINI_API_KEY=...`, start JARVIS,
then **Settings → AI provider → gemini → Activate → Test connection**. Read [docs/PROVIDERS.md](docs/PROVIDERS.md)
first (free-tier data use, limits). Never paste keys into a chat. An AI subscription (Gemini app, ChatGPT Plus)
does **not** include API access.

## Verify
```powershell
.venv\Scripts\python scripts\acceptance.py   # automated acceptance checklist + live process demo
.venv\Scripts\python scripts\demo.py         # live demo incl. restart, files, STOP
```
Manual Windows checks: [docs/ACCEPTANCE.md](docs/ACCEPTANCE.md) (MAN-01 … MAN-12).

## Documentation
| Topic | File |
|---|---|
| Status, verification labels, next steps | [docs/PROJECT_STATUS.md](docs/PROJECT_STATUS.md) |
| Architecture (component, sequence, data-flow diagrams) | [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) |
| Permission scopes, agent and tool matrix | [docs/PERMISSIONS.md](docs/PERMISSIONS.md) |
| File intelligence and management | [docs/FILE_INTELLIGENCE.md](docs/FILE_INTELLIGENCE.md) |
| Computer control, screen vision | [docs/COMPUTER_CONTROL.md](docs/COMPUTER_CONTROL.md) |
| Security and privacy | [docs/SECURITY_PRIVACY.md](docs/SECURITY_PRIVACY.md) |
| Threat model | [docs/THREAT_MODEL.md](docs/THREAT_MODEL.md) |
| Agents | [docs/AGENTS.md](docs/AGENTS.md) |
| AI providers / voice / memory | [docs/PROVIDERS.md](docs/PROVIDERS.md), [docs/VOICE.md](docs/VOICE.md), [docs/MEMORY.md](docs/MEMORY.md) |
| Windows install | [docs/WINDOWS.md](docs/WINDOWS.md) |
| Troubleshooting | [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md) |
| Acceptance checklist / test report | [docs/ACCEPTANCE.md](docs/ACCEPTANCE.md), [docs/TEST_REPORT.md](docs/TEST_REPORT.md) |
| Known limitations | [docs/LIMITATIONS.md](docs/LIMITATIONS.md) |
| Operations (data, backups, STOP) | [docs/RUNBOOK.md](docs/RUNBOOK.md) |
| Offline commands | [docs/COMMAND_GRAMMAR.md](docs/COMMAND_GRAMMAR.md) |
| Changelog / ADRs | [docs/CHANGELOG.md](docs/CHANGELOG.md), [docs/adr/](docs/adr/) |

## Project layout
```
app/          FastAPI app, orchestrator + agents, policy, approvals, runs, providers, memory, voice
app/permissions/  scopes, authorized folders + path guard, cancellation / emergency stop
app/files/    extraction, OCR, index, analysis, code analysis, file manager, archives, document generation
app/desktop/  computer control engine, Windows backend, simulation backend, overlay, system monitor
app/vision/   screenshots, OCR, redaction, retention
app/web/      SSRF-safe fetcher, search services, research, controlled browser
app/dev/      sandbox, git (read-only), log analysis
app/tools/    tool definitions (83) used by the agents
tests/        offline tests (mocked providers, simulated desktop), opt-in live tests (-m live)
scripts/      check_env.py, demo.py, acceptance.py
```
