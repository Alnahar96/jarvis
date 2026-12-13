# Computer control, screen vision and the developer sandbox (0.3)

## Computer control engine (`app/desktop/engine.py`)
```mermaid
flowchart LR
  T["tool call"] --> P["policy: APP_LAUNCH / DESKTOP_CONTROL scope, approval, STOP latch"]
  P --> E["engine checks: backend available · STOP · cancel token · action budget · repetition · fail-safe corner"]
  E --> W{"target window allowed?"}
  W -- "protected (terminal, UAC, password manager, security settings) or not allowlisted" --> X["refused"]
  W -- yes --> B["backend call in a thread with timeout"]
  B --> V["verification: re-read windows / control value / clipboard / volume"]
  V --> L["history + run timeline (verified true/false/null)"]
```
- **Backends** (`JARVIS_DESKTOP_BACKEND`): `auto`/`windows` → `desktop/windows.py` (user32 via ctypes, psutil,
  pywinauto UI Automation, optional pycaw); `mock` → `desktop/mock.py` (simulation for tests and demos); `off`.
  On Linux/macOS there is no backend: tools answer `desktop_unavailable`.
- **Allowlist** (Computer → Allowed applications): VS Code, Notepad, File Explorer, Calculator enabled; Word, Excel,
  PowerPoint disabled by default. Custom apps need an absolute `.exe` path. Apps start with **an argument list**
  (`[exe, authorized path]`), never through a shell. `open_path` only opens document types (never `.exe/.bat/.ps1/.lnk`).
- **Input rules**: keyboard/mouse only into the foreground window of an allowlisted app; never into terminals,
  PowerShell, UAC/credential prompts, password managers, Registry Editor, Task Manager, Windows Security; `Win` key
  combinations, Ctrl+Alt+Del, Ctrl+Shift+Esc and Alt+F4 are blocked. Structured UI Automation (`invoke_control`,
  `set_control_text`) is preferred over typing and coordinate clicks.
- **Limits**: `JARVIS_DESKTOP_MAX_ACTIONS_PER_TASK` (25), `JARVIS_DESKTOP_ACTION_TIMEOUT_S` (10 s), the same
  consequential action at most 3× in a row, launch verification window 20 s.
- **Verification**: launch → a new window of the expected process (with the folder name in the title) appears;
  focus → foreground window matches; state → minimized/maximized flags; set text → value read back; clipboard and
  volume read back (volume exact only with pycaw). Typing and invoking report `verified: null` (no observable state).
- **Emergency stop**: the red STOP button, `Ctrl+Alt+S` / `Pause` in the UI, the overlay window's STOP button, or the
  mouse in the top-left screen corner during automation. STOP cancels all runs, releases modifier keys and mouse
  buttons, closes the automation browser, kills sandbox processes and latches: automation stays blocked until you press
  **Re-arm automation**.
- **Indicator**: a red banner in the dashboard while a task controls the computer, plus an always-on-top overlay window
  (`desktop/overlay.py`, tkinter) on real backends. *Untested in the build workspace.*
- **Not done by design**: no elevation, no interaction with the secure desktop/UAC/lock screen, no form submission,
  messages, purchases or financial actions through the desktop.

## System monitor (`desktop/system.py`)
psutil snapshot: CPU %, memory, fixed disks, battery, uptime, largest processes, zombie/stopped processes, JARVIS's own
memory. Windows that do not respond (`IsHungAppWindow`) are flagged by `running_apps`.

## Screen vision (`vision/screen.py`)
1. A capture happens only for a tool call (SCREEN_CAPTURE scope, "ask" by default) or the dashboard button — never
   continuously. While capturing, the dashboard shows an amber banner; every capture is audited.
2. Targets: active window (rectangle from the desktop backend), whole screen (all monitors on Windows), region.
   Password managers / UAC / logon windows are refused.
3. Local OCR (Tesseract/Windows OCR) → text lines + word boxes; UI elements of the active window (UI Automation).
4. Redaction: lines that look like credentials, card numbers, IBANs, e-mail addresses or long digit runs, and
   password fields, are blacked out in the image and replaced by `[redacted]` in the text. Only the redacted image is
   stored (`data/screens`), and it expires after `JARVIS_SCREENSHOT_RETENTION_HOURS` (24; 0 = never stored).
5. `detected_errors`: Python/JS/Java tracebacks and compiler messages with file, line and a known cause.
6. `locate_on_screen`: screen coordinates of a button/text (UI Automation first, OCR second).
7. `analyze_screenshot` sends the **redacted, downscaled** PNG to the active cloud model only after an approval
   (EXTERNAL_DATA_TRANSFER, never "allow"). Gemini: `inlineData image/png`; OpenAI: `input_image` data URL.

## Developer sandbox (`dev/sandbox.py`)
Fixed templates only: `pytest`, `unittest`, `compileall`, `npm test` — validated target/keyword arguments, no shell,
no model-written command lines. Each run (always approved, preview shows the command and limits):
copy project (without `.git`, venvs, `node_modules`, protected files; ≤ 300 MB) → scrubbed environment (no keys,
HOME/TEMP inside the copy) → limits (POSIX rlimits: CPU, address space, file size, core; Windows Job Object: memory,
32 processes, CPU time, kill-on-close) → network blocked (Linux: `unshare -rn` network namespace; elsewhere a Python
socket guard + dead proxy — **best effort, only for Python processes**) → wall-clock timeout, output cap → process tree
killed → copy deleted. `install_dependencies` creates a separate venv under `data/sandbox-venvs` (needs network,
always asks). `JARVIS_CODE_EXECUTION=off` disables everything; `JARVIS_CODE_REQUIRE_NETWORK_ISOLATION=true` refuses to
run without OS-level network isolation. **Not a security boundary against malicious code** — it runs as your user.

## Browser (`web/browser.py`)
Playwright persistent context in `data/browser-profile` (Windows: Microsoft Edge channel, no download), its own
thread, background networking disabled. Every request passes a guard (http/https only, private/loopback addresses
blocked unless `JARVIS_WEB_ALLOW_PRIVATE_HOSTS`, consumer AI sites such as chatgpt.com/gemini.google.com refused).
Read = BROWSER_READ; fill/click = BROWSER_WRITE (asks); `browser_submit` always asks; password/card/OTP/IBAN fields
are never filled; submit buttons cannot be clicked through `browser_click`; CAPTCHAs are reported, not solved;
downloads only through `download_file` (allowed document types, ≤ 50 MB, into an authorized folder).

## 0.7.0 additions
- **App discovery** (`app/desktop/discovery.py`, dashboard / `GET /api/computer/apps/discover`): suggestions from
  Start Menu shortcuts (read with a stdlib parser of the Shell Link format), the *App Paths* registry key and Store
  apps (`Get-StartApps`). Terminals, shells, credential/security tools and uninstallers are never suggested. Nothing
  is started or added: the owner adds a suggestion to the allowlist. Store apps are started through
  `explorer.exe shell:AppsFolder\<AppUserModelID>`.
- **`close_window`** (confirmation, DESKTOP_CONTROL): like clicking X (`WM_CLOSE`) for windows of allowlisted apps;
  never force-quits; if the app asks "save changes?", JARVIS reports the dialog and leaves it to you.
- **`desktop_sequence`** (confirmation): up to 20 steps - start, switch, minimize/maximize, press a control or set a
  field via UI Automation, type, keys, click at coordinates (at most 5), wait, close - shown together and approved
  once. Each step uses the same engine checks as a single action (allowlist, protected windows, budget,
  verification). It stops at the first step that cannot be verified and immediately on STOP. It needs every scope
  its steps need; a step tool set to *off* blocks the whole sequence.
- **Switching apps** stays `focus_window` (by title fragment or process); workflows can chain desktop tools too, each
  with its own approval.
- Verification: simulated desktop (MockDesktop) and shortcut files built to the specification; Windows untested
  (MAN-33).
