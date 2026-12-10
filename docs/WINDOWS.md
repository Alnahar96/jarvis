# Windows installation and troubleshooting

Tested in the build workspace on Linux (Python 3.12.3). **Not yet run on Windows** — the code avoids
Windows pitfalls (pathlib, UTF-8 everywhere, `tzdata`, no shell commands), but please report anything odd.

## Install (PowerShell)
```powershell
# Prerequisites: Python 3.12 (python.org, tick "Add to PATH"), Git for Windows, Chrome or Edge
Expand-Archive jarvis-0.2.0.zip -DestinationPath C:\Projects
cd C:\Projects\jarvis
py -3.12 scripts\check_env.py
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]" -c constraints.txt
.venv\Scripts\python -m pytest -q                     # expect: all passed, 2 skipped (live tests)
.venv\Scripts\python scripts\acceptance.py           # acceptance checklist
.venv\Scripts\python -m app                          # open http://127.0.0.1:8000
```
Optional local speech-to-text: `.venv\Scripts\python -m pip install -e ".[voice]"` then
`JARVIS_STT_ENGINE=local_whisper` in `.env` (first use downloads the Whisper model).

Optional Gemini: create `.env` from `.env.example`, set `JARVIS_GEMINI_API_KEY=...` (see docs/PROVIDERS.md).

## Upgrading from 0.1.0
Copy your old `data\jarvis.db` into the new folder (or keep the folder and replace the code). Migrations
v2/v3 run automatically, preserve all tasks/notes/messages and copy notes into memory (not shared with any
cloud provider). Back up `data\jarvis.db` first (stop JARVIS, copy the file).

## Troubleshooting
| Symptom | Fix |
|---|---|
| `Activate.ps1 cannot be loaded` | Use `.venv\Scripts\python ...` directly (no activation needed) |
| Timezone error at startup | `.venv\Scripts\python -m pip install tzdata` |
| Port 8000 busy | `JARVIS_PORT=8010` in `.env`, open that port |
| "local session ended" banner | JARVIS restarted — reload the page |
| HTTP 400 `invalid_host` | use `http://127.0.0.1:<port>`; keep uvicorn `--port` equal to `JARVIS_PORT` |
| Config error mentioning "billable" | OpenAI / Gemini paid tier needs `JARVIS_ALLOW_PAID_USAGE=true` + cost limit |
| Config error "needs an API key" | `JARVIS_PROVIDER=gemini` without `JARVIS_GEMINI_API_KEY` |
| `provider_rate_limited` (429) | Gemini free-tier quota reached; wait (RPD resets at midnight Pacific) or switch to fake |
| `provider_auth_failed` | wrong/revoked key; check `.env` (never paste the key into chat) |
| Microphone: permission denied | Chrome/Edge: lock icon → Site settings → Microphone → Allow |
| Mic button does nothing in Firefox | Firefox has no SpeechRecognition; use `local_whisper` |
| "No Arabic voice installed" | Windows Settings → Time & language → Speech → Add voices |
| On-device recognition download prompt | accept once per language, or untick on-device in Settings → Voice |
| `local_whisper` unavailable | `pip install -e ".[voice]"`; first transcription needs internet for the model download |
