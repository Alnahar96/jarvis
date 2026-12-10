# Windows installation and troubleshooting

Tested in the build workspace on Linux (Python 3.12.3). **Not yet run on Windows.** The 0.3 Windows parts —
desktop backend (`app/desktop/windows.py`: ctypes SendInput/EnumWindows, pywinauto UI Automation, pycaw),
the STOP overlay, Windows OCR, Job Object sandbox limits and the Edge browser channel — are **implemented but
untested**. Their logic is covered by simulated tests; please run the MAN-06…MAN-12 checks in docs/ACCEPTANCE.md.

## Install (PowerShell)
```powershell
# Prerequisites: Python 3.12 (python.org, tick "Add to PATH"), Git for Windows, Chrome or Edge
Expand-Archive jarvis-0.3.0.zip -DestinationPath C:\Projects
cd C:\Projects\jarvis
py -3.12 scripts\check_env.py
py -3.12 -m venv .venv
# dev = tests; browser = Playwright (uses your installed Edge, no browser download needed);
# windows = pywinauto (UI Automation) + pycaw (volume)
.venv\Scripts\python -m pip install -e ".[dev,browser,windows]" -c constraints.txt
.venv\Scripts\python -m pytest -q                     # expect: all passed, 2 skipped (live tests)
.venv\Scripts\python scripts\acceptance.py           # acceptance checklist
.venv\Scripts\python -m app                          # open http://127.0.0.1:8000
```
Optional local speech-to-text: `.venv\Scripts\python -m pip install -e ".[voice]"` then
`JARVIS_STT_ENGINE=local_whisper` in `.env` (first use downloads the Whisper model).

### 0.3 optional components
| Component | Install | Check |
|---|---|---|
| OCR (scanned PDFs, images, screenshots) | Tesseract from the UB Mannheim installer (github.com/UB-Mannheim/tesseract/wiki); in the installer tick **German** and **Arabic** under additional language data. Default path `C:\Program Files\Tesseract-OCR\tesseract.exe` is found automatically; otherwise set `JARVIS_TESSERACT_CMD` | `scripts\check_env.py` lists `tesseract` and languages `ara deu eng` |
| Windows OCR (alternative, no install) | `JARVIS_OCR_ENGINE=windows` + `pip install winrt-runtime winrt-Windows.Media.Ocr winrt-Windows.Globalization winrt-Windows.Graphics.Imaging winrt-Windows.Storage.Streams` and the Arabic/German language packs in Windows settings | untested — prefer Tesseract |
| Browser | nothing — JARVIS uses Microsoft Edge (`JARVIS_BROWSER_CHANNEL=msedge`, default on Windows) with its own profile in `data\browser-profile` | `check_env.py` reports the browser line |
| Desktop control | `.[windows]` extra (above). DESKTOP_CONTROL scope is **off** until you set it to *ask* in Permissions | Computer dialog shows backend `windows` |

Folder access: nothing is readable until you add a folder (**Files → Add folder**). Start with a test folder,
read-only, cloud access off. JARVIS refuses drive roots, `C:\Windows`, `Program Files`, your whole profile
and AppData (except `AppData\Local\Temp`).

Optional Gemini: create `.env` from `.env.example`, set `JARVIS_GEMINI_API_KEY=...` (see docs/PROVIDERS.md).

## Upgrading from 0.1.0 / 0.2.0
Copy your old `data\jarvis.db` into the new folder (or keep the folder and replace the code). Migrations
v2–v4 run automatically and preserve all tasks/notes/messages/memories (v2 copies notes into memory, not shared
with any cloud provider; v4 adds folders, runs, documents, file journal, screenshots and web sources). Back up `data\jarvis.db` first (stop JARVIS, copy the file).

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
| Files: "path_not_authorized" | add the folder in Files → Add folder; use the label JARVIS shows (`label/sub/file.pdf`) |
| Files: "protected_file" | the file looks like a credential/system file (`.env`, keys, browser data); JARVIS will not read it |
| Files: Recycle bin restore | deletions go to the Windows recycle bin; Files → History shows what to restore |
| OCR returns nothing / "ocr_unavailable" | install Tesseract with deu/ara (above) or set `JARVIS_OCR_ENGINE=off` |
| Computer dialog: backend `mock` or unavailable | install `.[windows]`; `JARVIS_DESKTOP_BACKEND=windows`; restart |
| Desktop actions denied `scope_off:DESKTOP_CONTROL` | Permissions → DESKTOP_CONTROL → ask |
| App window not found after launch (`not_verified`) | slow start: retry; check the app path in Computer → Apps; JARVIS never reports it as done |
| Typing into an elevated (admin) window fails | by design: Windows blocks input into higher-integrity windows (UIPI); JARVIS does not bypass it |
| Emergency stop active | the UI banner → **Re-arm** after you checked what happened |
| Browser: "Executable doesn't exist" | install Edge, or `playwright install chromium` and `JARVIS_BROWSER_CHANNEL=` (empty) |
| Browser: "captcha_detected" | the site wants a human check; JARVIS does not solve CAPTCHAs — open it yourself |
| Code execution "code_execution_unavailable" | `JARVIS_CODE_REQUIRE_NETWORK_ISOLATION=true` cannot be met on Windows; set it to false to accept the Python-only network guard, or `JARVIS_CODE_EXECUTION=off` |
| Antivirus flags `python.exe` controlling input | expected for SendInput automation; allow it only if you trust this installation |
