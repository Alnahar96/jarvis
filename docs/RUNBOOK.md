# Runbook — JARVIS 0.4 (Windows PowerShell)

Installation and troubleshooting: see [WINDOWS_SETUP.md](WINDOWS_SETUP.md). Providers: [PROVIDERS.md](PROVIDERS.md). Voice: [VOICE.md](VOICE.md).
Problems: [TROUBLESHOOTING.md](TROUBLESHOOTING.md).

## Daily operation (0.4)
| Task | Command |
|---|---|
| Start (hidden, opens the browser) | `powershell -ExecutionPolicy Bypass -File .\start.ps1` |
| Stop | `powershell -ExecutionPolicy Bypass -File .\stop.ps1` (running tasks become "paused (interrupted)") |
| Change provider / key / first folder | `.\configure.ps1` |
| Diagnostics without secrets | `.\diagnose.ps1` → `data\diagnostics-*.txt` |
| Logs | `data\logs\jarvis-*.out.log` / `*.err.log` (20 newest kept) |
| Windows self-test | `.venv\Scripts\python scripts\windows_acceptance.py` |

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
- 0.3 folders next to the database (`JARVIS_DATA_DIR`):

  | Folder | Content | Retention |
  |---|---|---|
  | `data\uploads` | files you uploaded (managed folder `uploads`, read-write, private) | until you delete them |
  | `data\output` | generated documents/reports/ZIPs (managed folder `jarvis-output`) | until you delete them |
  | `data\backups` | originals saved before overwrites/code changes (used by Undo) | until you delete them |
  | `data\screens` | redacted screenshots | `JARVIS_SCREENSHOT_RETENTION_HOURS` (24 h); deleted at startup and whenever screenshots are listed |
  | `data\browser-profile` | JARVIS's own browser profile (cookies of sites it visited) | delete the folder to reset |
  | `data\sandbox`, `data\sandbox-venvs` | disposable project copies / test environments | removed after each run (venvs kept for reuse) |
  | `data\models` | multilingual search model (only with `JARVIS_EMBEDDINGS=local`) | delete to free space; downloads again on use |
  | `data\logs`, `data\jarvis.pid` | logs and PID of `start.ps1` | 20 newest logs kept |
  | `data\diagnostics-*.txt`, `data\windows-acceptance-*.md` | reports you create | until you delete them |
- Your own files stay where they are; JARVIS stores only an index (text chunks) of authorized folders in the
  database. Removing a folder in Files removes its index.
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

## Emergency stop and kill switch
- **STOP** (red button in the header, `Ctrl+Alt+S` or `Pause` in the UI, the overlay window, or the mouse in the
  top-left screen corner during automation): cancels all running tasks, releases held keys/mouse buttons,
  closes the controlled browser and kills sandboxed processes. New automation is refused until you press
  **Re-arm** (banner). API: `POST /api/stop`, `POST /api/stop/rearm`.
- Stopping the process (Ctrl+C) stops everything; there are no background workers or scheduled jobs.
- Cut cloud access without stopping: Settings → AI provider → `fake` → Activate (and/or remove keys from `.env`).
- Revoke access: Permissions → set scopes to *off*; Files → remove folders.

## Audit and history
- Action history: Permissions dialog → *Action history* (`GET /api/actions`); task timelines in the Timeline tab.
- File operations and undo: Files → History. Web sources with retrieval time: `GET /api/web/sources`.

## Data export, retention
Settings → Memory & privacy → Export my data (JSON) / Apply retention now. Retention also runs at startup.

## 0.5: interrupted actions, stopping tasks, diagnostics
- **After a crash**: nothing to do. At startup JARVIS reconciles every interrupted action against the disk
  (`operations` / `effect_log` tables) and the affected tasks wait as *paused (interrupted)*. The timeline shows
  `operation_recovered` events with done / not done / partial / unknown. Press **Continue** when ready.
- **Uncertain actions** (desktop input, browser clicks, partial batches) are never repeated without a new approval
  labelled "May already have happened before an interruption" - check the real state before approving.
- **A task stays "stopping"**: an action that cannot be interrupted is finishing (it can no longer change anything).
  `GET /api/workers` lists it. Restarting JARVIS also ends it; the task then becomes *cancelled*.
- **Diagnostics**: `diagnose.ps1` or `/api/diagnostics` -> `data\diagnostics-*.zip` (sanitized; safe to send).
- **Data**: `data\.setup-done` marks a finished setup page (delete it to see the setup page again);
  `data\models` holds the offline-installed embedding model.
