# JARVIS — personal assistant (release 0.1)

A local-first assistant built incrementally from `JARVIS_Engineering_Blueprint.md`.
Release 0.1 is a **text MVP**: chat in English, German and Arabic; local tasks; explicit notes;
conversation history; audit log; and confirmation before destructive actions. It runs entirely
offline with a **deterministic fake provider**, so no API key, internet or paid credits are needed.

> Fake mode understands a fixed command grammar (type `help`, `hilfe` or `مساعدة`), not free-form
> conversation. See [docs/COMMAND_GRAMMAR.md](docs/COMMAND_GRAMMAR.md).

## Quick start (Windows PowerShell)

Prerequisites: Python 3.12 and Git (check with `py -3.12 --version` and `git --version`).

```powershell
cd jarvis
py -3.12 scripts\check_env.py                     # optional: prerequisite check
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"
.venv\Scripts\python -m pytest -q                 # run the tests (offline)
.venv\Scripts\python -m app                       # start JARVIS
# open http://127.0.0.1:8000 in your browser; Ctrl+C in the terminal stops it
```

The blueprint's original commands work too (`.venv\Scripts\Activate.ps1`, then
`python -m uvicorn app.main:app --host 127.0.0.1 --port 8000`). If PowerShell blocks `Activate.ps1`,
use the `.venv\Scripts\python ...` form above — no activation needed.

Exact versions that were tested are in `constraints.txt`. For an identical install:
`.venv\Scripts\python -m pip install -e ".[dev]" -c constraints.txt`

## Try it
1. `What time is it?`
2. `Add a task: Study integration` → `List tasks`
3. `Save an explicit note: Prefer Arabic`
4. Stop (Ctrl+C) and restart JARVIS, reload the page → `List tasks and notes`
5. `complete task 1` → `delete note 1` → press **Confirm**
6. Check the **Audit** panel: `external provider calls: 0`

Automated version of this scenario against a real server process, including the restart:
```powershell
.venv\Scripts\python scripts\demo.py
```

## Configuration
Optional. Copy `.env.example` to `.env` (git-ignored) and adjust. Defaults: `JARVIS_PROVIDER=fake`,
`JARVIS_TIMEZONE=Europe/Berlin`, `JARVIS_DB_PATH=data/jarvis.db`, port 8000. The server always binds to
`127.0.0.1`. Never put real keys in `.env.example`.

## Project layout
```
app/            FastAPI app, orchestrator, policy, approvals, providers/, tools/, static/ UI
tests/          unit, API, security and end-to-end tests (offline, temporary databases)
scripts/        check_env.py (prerequisites), demo.py (live demo with restart)
docs/           PROJECT_STATUS, IMPLEMENTATION_CHECKLIST, THREAT_MODEL, RUNBOOK, COMMAND_GRAMMAR, adr/
CLAUDE.md       permanent instructions for coding agents
```

## Status
See [docs/PROJECT_STATUS.md](docs/PROJECT_STATUS.md). Phase 0 + Phase 1 are implemented; work stops at the
phase gate until the owner approves the next phase.
