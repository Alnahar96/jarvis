# Runbook — JARVIS 0.2 (Windows PowerShell)

Installation and troubleshooting: see [WINDOWS.md](WINDOWS.md). Providers: [PROVIDERS.md](PROVIDERS.md). Voice: [VOICE.md](VOICE.md).

All commands run from the project folder. Activation of the venv is not required: call
`.venv\Scripts\python` directly (this avoids PowerShell execution-policy problems).

## Start / stop
```powershell
.venv\Scripts\python -m app          # http://127.0.0.1:8000  (Ctrl+C to stop)
```
Equivalent to the blueprint command `python -m uvicorn app.main:app --host 127.0.0.1 --port 8000`.
If you start uvicorn directly with a different `--port`, also set `JARVIS_PORT` to the same value,
otherwise the Host check rejects the browser (HTTP 400 `invalid_host`).

After a restart, reload the browser tab: each launch creates new session/CSRF tokens.

## Verify
```powershell
.venv\Scripts\python scripts\check_env.py     # prerequisites
.venv\Scripts\python -m pytest -q             # automated tests (offline)
.venv\Scripts\python scripts\demo.py          # live demo incl. restart, temp DB
```

## Data
- Location: `data\jarvis.db` (+ `-wal`/`-shm` files while running). Configure with `JARVIS_DB_PATH`.
- **Backup:** stop JARVIS, then copy `data\jarvis.db` to a private location (not into the repo).
- **Restore:** stop JARVIS, replace `data\jarvis.db` with the backup, delete any `jarvis.db-wal`/`-shm`, start.
- **Reset (deletes everything):** stop JARVIS and delete the `data` folder.
- Schema version: `GET /health` → `schema_version`. Migrations run automatically at startup and never drop data.
  A database from a newer JARVIS version is refused at startup instead of being modified.

## Troubleshooting
| Symptom | Fix |
|---|---|
| `Activate.ps1 cannot be loaded` | Use `.venv\Scripts\python ...` directly, or `Set-ExecutionPolicy -Scope Process Bypass` |
| `ZoneInfoNotFoundError` / timezone config error | `.venv\Scripts\python -m pip install tzdata` (normally installed automatically) |
| Port 8000 in use | Set `JARVIS_PORT=8010` in `.env` (and open that port in the browser) |
| UI says "local session ended" | Server restarted — reload the page |
| HTTP 400 `invalid_host` | Open `http://127.0.0.1:<JARVIS_PORT>` (not a LAN IP); keep uvicorn `--port` and `JARVIS_PORT` equal |
| Config error at startup | Read the listed `JARVIS_*` variable; e.g. only `JARVIS_PROVIDER=fake` is valid in 0.1 |

## Kill switch
There are no background workers. Stopping the process stops everything. To cut cloud access immediately
without stopping: Settings → AI provider → `fake` → Activate (and/or remove the keys from `.env`).

## Data export, retention
Settings → Memory & privacy → Export my data (JSON) / Apply retention now. Retention also runs at startup.
