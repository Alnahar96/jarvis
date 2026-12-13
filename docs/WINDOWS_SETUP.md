# Windows setup (0.7.0)

Built and tested in a Linux workspace. **Not yet run on Windows**: the PowerShell scripts, the Windows desktop
backend, the STOP overlay, Windows OCR, the Edge channel, Job Object limits, process-tree kills and - new in 0.6 - the
Windows hardware probes, Windows voices, tray icon and global hotkeys are implemented but untested (PowerShell could
not be installed in the build workspace). The fastest first real run is the GitHub
Actions workflow (section 6); on the laptop, run the checks in section 5 and send the report.

## 1. Install (about 5-10 minutes, no administrator rights)
1. Install **Python 3.12** for your user if `py -3.12 --version` fails:
   `winget install -e --id Python.Python.3.12 --scope user` (or python.org, tick *Add python.exe to PATH*).
2. Unzip `jarvis-0.6.0.zip`, e.g. to `C:\Users\<you>\JARVIS` (a folder you own; not `Program Files`).
3. Open **PowerShell** in that folder (File Explorer → address bar → `powershell` → Enter) and run:
   ```powershell
   powershell -ExecutionPolicy Bypass -File .\install.ps1
   ```
   `-ExecutionPolicy Bypass` applies to this one command only; nothing on the system is changed.
   Options: `-Embeddings` (multilingual search model support), `-Shortcut` (Start-menu entry), `-Dev` (tests),
   `-Voice` (local Whisper), `-HandsFree` (0.6: "Hey JARVIS" wake word + offline eSpeak voice + tray icon; downloads
   ~3 MB of checksum-pinned models), `-Tray` (only the tray icon), `-NonInteractive` (asks nothing - for scripted
   installs/CI), `-ConsoleWizard` (the old setup questions in the console instead of the browser page).
   Recommended for voice: `.\install.ps1 -Voice -HandsFree` ([VOICE_SETUP.md](VOICE_SETUP.md)).

What `install.ps1` does: checks Windows, Python 3.12, free disk space and Edge; creates `.venv` in the folder;
installs the pinned dependencies (`constraints.txt`); offers Tesseract via winget (optional, the installer may ask
Windows for permission - tick **German** and **Arabic** under *Additional language data*); creates your private
`.env` (light profile, code execution off); runs `scripts\check_env.py`.

### The setup page (0.5)
`start.ps1` opens **http://127.0.0.1:8000/setup** until setup is finished (later: the banner in the main page, or
open `/setup` yourself). In English, German or Arabic:
1. **AI** - Google Gemini free tier (paste the key into the page - never into a chat; it is saved only in `.env` and
   tested right away), Ollama on this computer (shows the installed models and suggests small ones for a laptop), or
   no AI for now.
2. **Microphone** - a 4-second level test in the browser; nothing is recorded or sent.
3. **Folders** - add the folders JARVIS may use (read-only is safest); Documents/Desktop/Downloads are suggested.
4. **Computer** - checks that Windows UI Automation sees your windows; "Try it" opens Notepad once.
5. **Mode** (0.6) - shows the detected hardware and the recommended operating mode; Light is the default
   ([OPERATING_MODES.md](OPERATING_MODES.md)).
6. **Finish** - also offers the diagnostic report.

`configure.ps1` still runs the console questions if you prefer them.

## 2. Start, stop, diagnose
| Action | Command | Notes |
|---|---|---|
| Start | `powershell -ExecutionPolicy Bypass -File .\start.ps1` | runs hidden, waits for `/health`, opens the browser; logs in `data\logs` |
| Start with visible log | `.\start.ps1 -Foreground` | Ctrl+C stops |
| Stop | `powershell -ExecutionPolicy Bypass -File .\stop.ps1` | stops only this installation's process tree |
| Settings | `.\configure.ps1` | AI provider, key, folder |
| Problems | `.\diagnose.ps1` | writes `data\diagnostics-*.zip`: report, summary with problems and fixes, log tail - no keys, user/computer names, paths, document names or contents |

Running tasks survive a stop or crash: after the next start they show **Paused (interrupted by a restart)** with a
**Continue** button. JARVIS first checks what really happened to the interrupted actions (files are checked on disk)
and never repeats a finished change; anything it cannot check needs your approval again.

## 3. Optional components
| Component | Install | Check |
|---|---|---|
| OCR (scans, images, screenshots) | `winget install -e --id UB-Mannheim.TesseractOCR --interactive` (tick German + Arabic) or the installer from github.com/UB-Mannheim/tesseract/wiki | `check_env.py`: `tesseract ... eng+deu+ara` |
| Windows OCR (alternative) | `JARVIS_OCR_ENGINE=windows` + `pip install winrt-runtime winrt-Windows.Media.Ocr winrt-Windows.Globalization winrt-Windows.Graphics.Imaging winrt-Windows.Storage.Streams` and Windows language packs | untested - prefer Tesseract |
| Browser | nothing: JARVIS uses Microsoft Edge with its own profile (`data\browser-profile`) | `check_env.py` browser line |
| Desktop control | included (`windows` extra). DESKTOP_CONTROL is **off** until you set it to *ask* in Permissions | Computer dialog: backend `windows` |
| Multilingual search | `install.ps1 -Embeddings`, then `JARVIS_EMBEDDINGS=local`. The model (about 220 MB) downloads once; offline install: [EMBEDDINGS.md](EMBEDDINGS.md). **Not yet verified** | `scripts\verify_embeddings.py` |
| Local AI (Ollama) | install Ollama from ollama.com, `ollama pull qwen2.5:3b` (or another 3-4B model), then choose it on the setup page | the page tests it |
| Hands-free voice (0.6) | `install.ps1 -Voice -HandsFree`; then Hybrid or Power mode for "Hey JARVIS" | Settings -> Voice; W-22 |
| Tray icon + hotkeys (0.6) | `install.ps1 -Tray` (hotkeys need nothing); `JARVIS_TRAY`, `JARVIS_HOTKEYS` in `.env`, restart | System dialog -> Desktop; W-20, W-21 |
| Running project tests | off by default; `JARVIS_CODE_EXECUTION=trusted_only` and mark the folder "trusted code" in Files. NOT isolated | approval card says so |

| Connected services (0.7) | nothing to install; set each service up in **Integrations** ([INTEGRATIONS.md](INTEGRATIONS.md)). Secrets go to the Windows Credential Manager | MAN-30, MAN-31 |
| MCP servers / plugins (0.7) | Node.js for `npx`-based servers (`winget install OpenJS.NodeJS.LTS`); Python plugins use JARVIS's own Python. **Third-party code: install only what you trust** ([EXTENSIONS.md](EXTENSIONS.md)) | MAN-32 |

Folder access: nothing is readable until you add a folder (**Files → Add folder**). JARVIS refuses drive roots,
`C:\Windows`, `Program Files`, your whole profile and AppData (except `AppData\Local\Temp`).

## 3b. If something does not work: the doctor (0.6.1)
Run `.\doctor.ps1` first. It lists every problem it finds, `-Repair` shows exactly what it would change (nothing is
modified until you add `-Apply`), and `-Export` writes a sanitized zip you can send or open in VS Code. Details:
[TROUBLESHOOTING.md](TROUBLESHOOTING.md).

## 4. Upgrading
From 0.6.x to 0.7.0: stop JARVIS, back up `data\`, unzip 0.7.0 over a copy of the folder (keep `.env` and `data\`),
run `install.ps1` again. The database migrates from v7 to v8 automatically (new tables for incoming webhooks and
workflows; nothing else changes - tested with data written by the real 0.6.0 code). Nothing new is switched on:
integrations, MCP servers, plugins and workflows start empty.

### From 0.1 ... 0.5.1
From 0.5.x to 0.6.0 nothing migrates (schema stays v7): stop JARVIS, back up `data\`, unzip 0.6.0 over a copy of the
folder (keep `.env` and `data\`), run `install.ps1` again (with `-Voice -HandsFree` if you want voice). Your mode
starts as Light (`JARVIS_PROFILE=standard` becomes Hybrid). From older versions: unzip over a copy of the old folder (keep `.env` and `data\`), run `install.ps1`
again. Database migrations v2-v6 run automatically and keep all tasks, notes, memories, folders and runs (v6 adds the
"stopping" state, outcomes, operation records and the effect log). Your old `.env` keeps working; lines such as
`JARVIS_WATCH_INTERVAL_S=300` override the light profile - delete them to use it. `JARVIS_CODE_EXECUTION=approval`
now means off.

## 5. Verify on Windows
```powershell
.venv\Scripts\python scripts\windows_acceptance.py            # asks before every action
.venv\Scripts\python scripts\windows_acceptance.py --readonly # observes only
.venv\Scripts\python scripts\acceptance.py                    # automated suite + live demo (needs -Dev install)
```
`windows_acceptance.py` checks W-01 ... W-22: packages, OCR languages, window list, UI Automation, dialogs, launching
Notepad, menus, typing Arabic/German text, minimize/restore, clipboard (restored afterwards), volume, screenshot +
OCR, the STOP overlay, code execution (off by default; trusted-only with a Job Object), the Edge browser and the
light-mode performance on this computer, and (0.6) the hardware profile, monitors and DPI, Windows voices, a global
hotkey, the tray icon and the wake word's cost on your CPU. It writes `data\windows-acceptance-*.md`. The manual checks
MAN-01 ... MAN-33 are listed in [ACCEPTANCE.md](ACCEPTANCE.md).

## 6. Continuous integration on GitHub (first real Windows run)
Push the repository to a GitHub repository (private is fine). `.github/workflows/ci.yml` then runs on
`windows-latest`: all PowerShell scripts parse under Windows PowerShell 5.1, PSScriptAnalyzer, `install.ps1
-NonInteractive -Dev`, `scripts\db_check.py`, the full test suite (including the real-process tests), the acceptance
checklist, `start.ps1` -> `/health` + `/setup` -> `stop.ps1`, the read-only Windows checks, the light-mode measurement
and the diagnostics export; results are uploaded as the artifact `windows-evidence`. A Linux job runs the tests and the
browser UI check. Start the workflow manually with **embeddings = true** to download the multilingual model and
measure real retrieval (artifact `embeddings-evidence`). A CI runner is not your desktop: UI Automation on your own
apps stays a manual check.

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
