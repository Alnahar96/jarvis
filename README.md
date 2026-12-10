# JARVIS — personal assistant (release 0.2)

A local-first assistant built incrementally from `JARVIS_Engineering_Blueprint.md`. Runs on `127.0.0.1`
with a plain web UI in **English, German and Arabic (RTL)**.

- **Real AI (optional):** Google Gemini (preferred, free tier) or OpenAI (billed, off by default), with
  structured tool calling, budgets, token/cost tracking, and **no automatic switching** to paid providers.
  Without keys it runs offline with a deterministic fake provider.
- **Voice:** push-to-talk, on-device browser recognition where supported (or local Whisper / opt-in Gemini),
  spoken replies, cancel/stop controls, disclosure before audio leaves your computer.
- **Memory:** preferences, facts, projects, tasks, episodes and conversation summaries in SQLite with
  full-text search and local embeddings; consent for sensitive data; nothing goes to the cloud unless you allow it.
- **Agents:** Orchestrator + Personal Assistant, Memory, Research, Study and Developer agents with explicit
  permissions, limits and an audit trail. Destructive actions always need your confirmation.

## Quick start (Windows PowerShell)
```powershell
cd jarvis
py -3.12 scripts\check_env.py
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]" -c constraints.txt
.venv\Scripts\python -m pytest -q                 # offline, no API key needed
.venv\Scripts\python -m app                       # open http://127.0.0.1:8000
```
Use Chrome or Edge for voice. Type `help` (`hilfe`, `مساعدة`) to see what offline fake mode understands.

### Use Gemini (free tier)
Create a key in Google AI Studio, copy `.env.example` to `.env`, set `JARVIS_GEMINI_API_KEY=...`, start JARVIS,
then **Settings → AI provider → gemini → Activate → Test connection**. Read [docs/PROVIDERS.md](docs/PROVIDERS.md)
first (free-tier data use, limits, costs). Never paste keys into a chat.

## Verify
```powershell
.venv\Scripts\python scripts\acceptance.py   # automated acceptance checklist (+ live process demo)
.venv\Scripts\python scripts\demo.py         # 17-step live demo incl. restart
```

## Documentation
| Topic | File |
|---|---|
| Status, verified results, next steps | [docs/PROJECT_STATUS.md](docs/PROJECT_STATUS.md) |
| Architecture diagrams | [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) |
| Agents & permission matrix | [docs/AGENTS.md](docs/AGENTS.md) |
| AI providers | [docs/PROVIDERS.md](docs/PROVIDERS.md) |
| Voice | [docs/VOICE.md](docs/VOICE.md) |
| Memory | [docs/MEMORY.md](docs/MEMORY.md) |
| Windows install & troubleshooting | [docs/WINDOWS.md](docs/WINDOWS.md) |
| Acceptance checklist | [docs/ACCEPTANCE.md](docs/ACCEPTANCE.md) |
| Limitations & blockers | [docs/LIMITATIONS.md](docs/LIMITATIONS.md) |
| Threat model | [docs/THREAT_MODEL.md](docs/THREAT_MODEL.md) |
| Fake-mode commands | [docs/COMMAND_GRAMMAR.md](docs/COMMAND_GRAMMAR.md) |
| Changelog / ADRs | [docs/CHANGELOG.md](docs/CHANGELOG.md), [docs/adr/](docs/adr/) |

## Project layout
```
app/        FastAPI app, orchestrator + agents, providers, memory, voice, tools, policy, static UI
tests/      offline tests (mocked providers/speech), opt-in live tests (-m live)
scripts/    check_env.py, demo.py, acceptance.py
docs/       see table above
```
