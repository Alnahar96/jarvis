# Windows setup (0.4)

Built and tested in a Linux workspace. **Not yet run on Windows**: the PowerShell scripts, the Windows desktop
backend, the STOP overlay, Windows OCR, the Edge channel and the Windows sandbox limits are implemented but untested
(PowerShell could not be installed in the build workspace). Please run the checks in section 5 and send the report.

## 1. Install (about 5-10 minutes, no administrator rights)
1. Install **Python 3.12** for your user if `py -3.12 --version` fails:
   `winget install -e --id Python.Python.3.12 --scope user` (or python.org, tick *Add python.exe to PATH*).
2. Unzip `jarvis-0.4.0.zip`, e.g. to `C:\Users\<you>\JARVIS` (a folder you own; not `Program Files`).
3. Open **PowerShell** in that folder (File Explorer → address bar → `powershell` → Enter) and run:
   ```powershell
   powershell -ExecutionPolicy Bypass -File .\install.ps1
   ```
   `-ExecutionPolicy Bypass` applies to this one command only; nothing on the system is changed.
   Options: `-Embeddings` (multilingual search model support), `-Shortcut` (Start-menu entry), `-Dev` (tests),
   `-Voice` (local Whisper).

What `install.ps1` does: checks Windows, Python 3.12, free disk space and Edge; creates `.venv` in the folder;
installs the pinned dependencies (`constraints.txt`); offers Tesseract via winget (optional, the installer may ask
Windows for permission - tick **German** and **Arabic** under *Additional language data*); creates your private
`.env`; runs the **setup wizard**; runs `scripts\check_env.py`.

### The setup wizard (`configure.ps1` re-runs it)
Asks in English, German or Arabic for: AI provider (offline / Gemini free tier / Ollama local / OpenAI paid with a
daily limit), the API key (hidden input, stored only in `.env`, never shown again), an optional contact for the
Wikipedia User-Agent, multilingual search (if installed), a first folder (read-only; optional "watch for changes"),
and an optional connection test. Never paste keys into the chat.

## 2. Start, stop, diagnose
| Action | Command | Notes |
|---|---|---|
| Start | `powershell -ExecutionPolicy Bypass -File .\start.ps1` | runs hidden, waits for `/health`, opens the browser; logs in `data\logs` |
| Start with visible log | `.\start.ps1 -Foreground` | Ctrl+C stops |
| Stop | `powershell -ExecutionPolicy Bypass -File .\stop.ps1` | stops only this installation's process tree |
| Settings | `.\configure.ps1` | AI provider, key, folder |
| Problems | `.\diagnose.ps1` | writes `data\diagnostics-*.txt` (no keys) |

Running tasks survive a stop: after the next start they show **Paused (interrupted by a restart)** in the timeline
with a **Continue** button.

## 3. Optional components
| Component | Install | Check |
|---|---|---|
| OCR (scans, images, screenshots) | `winget install -e --id UB-Mannheim.TesseractOCR --interactive` (tick German + Arabic) or the installer from github.com/UB-Mannheim/tesseract/wiki | `check_env.py`: `tesseract ... eng+deu+ara` |
| Windows OCR (alternative) | `JARVIS_OCR_ENGINE=windows` + `pip install winrt-runtime winrt-Windows.Media.Ocr winrt-Windows.Globalization winrt-Windows.Graphics.Imaging winrt-Windows.Storage.Streams` and Windows language packs | untested - prefer Tesseract |
| Browser | nothing: JARVIS uses Microsoft Edge with its own profile (`data\browser-profile`) | `check_env.py` browser line |
| Desktop control | included (`windows` extra). DESKTOP_CONTROL is **off** until you set it to *ask* in Permissions | Computer dialog: backend `windows` |
| Multilingual search | `install.ps1 -Embeddings`, then `JARVIS_EMBEDDINGS=local` (wizard asks). The model (a few hundred MB) downloads once on first use | Files → search an Arabic word, find a German document |
| Local AI (Ollama) | install Ollama from ollama.com, `ollama pull <model>` (a 3-4B model for a low-end laptop), wizard → 3 | Settings → AI provider → ollama → Test |

Folder access: nothing is readable until you add a folder (**Files → Add folder**). JARVIS refuses drive roots,
`C:\Windows`, `Program Files`, your whole profile and AppData (except `AppData\Local\Temp`).

## 4. Upgrading from 0.1 / 0.2 / 0.3
Stop JARVIS, back up `data\`, unzip 0.4 over a copy of the old folder (keep `.env` and `data\`), run `install.ps1`
again. Database migrations v2-v5 run automatically and keep all tasks, notes, memories, folders and runs
(v5 adds resumable runs, per-tool rules, watched folders, document vectors and source dates).

## 5. Verify on Windows
```powershell
.venv\Scripts\python scripts\windows_acceptance.py            # asks before every action
.venv\Scripts\python scripts\windows_acceptance.py --readonly # observes only
.venv\Scripts\python scripts\acceptance.py                    # automated suite + live demo (needs -Dev install)
```
`windows_acceptance.py` checks W-01 … W-15: packages, OCR languages, window list, UI Automation, dialogs, launching
Notepad, menus, typing Arabic/German text, minimize/restore, clipboard (restored afterwards), volume, screenshot +
OCR, the STOP overlay, the sandbox and the Edge browser. It writes `data\windows-acceptance-*.md`. The manual checks
MAN-01 … MAN-17 are listed in [ACCEPTANCE.md](ACCEPTANCE.md).

## Troubleshooting
| Symptom | Fix |
|---|---|
| `install.ps1 cannot be loaded because running scripts is disabled` | start it with `powershell -ExecutionPolicy Bypass -File .\install.ps1` (only this process) |
| Windows says the script came from the internet | `Unblock-File .\*.ps1` once, or use `-ExecutionPolicy Bypass` as above |
| `Python 3.12 was not found` | `winget install -e --id Python.Python.3.12 --scope user`, open a NEW PowerShell window |
| `pip ... failed` during install | check internet/proxy; run `diagnose.ps1`; corporate proxies need `HTTPS_PROXY` set |
| start.ps1: "stopped during start-up" | read the printed log lines; usually a `.env` value (diagnose.ps1 shows which) |
| start.ps1: "Something already answers" | another JARVIS runs (e.g. `-Foreground` window) - close it or `stop.ps1` |
| stop.ps1: "not this JARVIS installation" | the PID file was stale; nothing was stopped; end the process in Task Manager if needed |
| Task shows "Paused (interrupted by a restart)" | press **Continue** in the timeline after checking what was done |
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
