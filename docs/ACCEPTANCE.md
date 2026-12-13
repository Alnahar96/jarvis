# Acceptance checklist — milestones 0.2 + 0.3 + 0.4 + 0.5 + 0.5.1 + 0.6.0

Automated part: `.venv\Scripts\python scripts\acceptance.py` (runs the full offline suite + live process demo
and prints this checklist with real results). Evidence types: **automated** = real code paths, no network;
**mocked** = provider HTTP / speech engine replaced by scripted fakes; **simulated** = desktop backend replaced by
`MockDesktop`; **real integration** = real program in the Linux build workspace (Tesseract, Xvfb, Chrome,
Playwright, Linux namespaces); **manual** = needs the owner's machine. A simulated or mocked result is not a
real-world verification on Windows.

| ID | Criterion | Evidence | Result (2026-12-11, build workspace) |
|---|---|---|---|
| AC-01 | 0.1 behaviour preserved | 112 regression tests | VERIFIED |
| AC-02 | Gemini structured tool calling, thought signatures, Arabic | mocked HTTP | VERIFIED |
| AC-03 | OpenAI Responses API mapping, store=false | mocked HTTP | VERIFIED |
| AC-04 | Paid usage off by default, no automatic billable failover | automated | VERIFIED |
| AC-05 | Limits, token tracking, timeouts, retries, cost estimates | mocked HTTP | VERIFIED |
| AC-06 | Model arguments validated; destructive actions confirmed | mocked | VERIFIED |
| AC-07 | Voice engines, external-audio consent, validation, chat integration | engines mocked | VERIFIED |
| AC-08 | Memory persistence, ranking, dedup, summaries, retention | automated | VERIFIED |
| AC-09 | Memory privacy: consent, secrets refused, authorization, edit/delete/export | automated | VERIFIED |
| AC-10 | Agents: routing, permissions, limits, honest capabilities | stub models | VERIFIED |
| AC-11 | Prompt injection and unauthorized tool requests | stub models | VERIFIED |
| AC-12 | Final scenario (spoken AR/DE → Gemini → memories → agent → task → stored → reply → audit) | STT + Gemini mocked; TTS verified separately in browser | VERIFIED (mocked) |
| AC-13 | Live server process demo incl. restart | real process, fake provider | VERIFIED |
| UI-01 | Voice UI, settings, memory manager, usage/agent/audit panels, EN/DE/AR RTL | headless Chrome 158 with fake mic / stubbed speech | VERIFIED |
| AC-14 | Security core: scopes in code, authorized folders, traversal/symlink/protected files, STOP | automated | VERIFIED |
| AC-15 | File intelligence: 16 formats, OCR (AR/DE), incremental index, search by name/content/meaning, summaries | real Tesseract + real files | VERIFIED |
| AC-16 | File management: verified copy/move/rename, overwrite/delete confirmation, undo, organize preview | automated | VERIFIED |
| AC-17 | Archives (zip slip, links, bombs); PDF/DOCX/CSV generation incl. Arabic | automated | VERIFIED |
| AC-18 | Cloud data boundary: private folder content never sent; secrets redacted | mocked Gemini HTTP | VERIFIED |
| AC-19 | Computer control: allowlist, verification, protected windows, limits, timeouts, STOP | **simulated** (MockDesktop) | VERIFIED (simulation) |
| AC-20 | Screen vision: approval, OCR, error detection, redaction, retention, cloud only after approval | automated + mocked HTTP | VERIFIED |
| AC-21 | Real screen capture + OCR on an X display | real integration (Xvfb + Chrome, Linux) | VERIFIED (Linux only) |
| AC-22 | Web research: URL policy, private-address blocking, citations, provenance, injection defence | mocked HTTP + real DNS/socket checks | VERIFIED |
| AC-23 | Controlled browser: separate profile, sensitive fields refused, submit only after approval | real Playwright + Chrome 158 (local pages) | VERIFIED (Linux) |
| AC-24 | Code sandbox: isolated copy, no secrets, no network, limits, STOP kills | real processes, Linux namespaces | VERIFIED (Linux) |
| AC-25 | Developer tools: diffs before changes, read-only git without hooks, log analysis, version compare | real git | VERIFIED |
| AC-26 | Runs: state machine, timeline, batch approval per task, cancellation, action budget | automated | VERIFIED |
| AC-27 | Scenarios A–H end to end | Gemini HTTP mocked, desktop simulated | VERIFIED (mocked/simulated) |
| UI-02 | 0.3 dashboard: STOP, timeline, approval previews, files, control, permissions, EN/DE/AR, mobile | headless Chrome 158 (18 checks) | VERIFIED |
| AC-28 | Execution engine: approvals stop and resume the run with real results, plans/replans, loop protection, pause/resume, budgets, report | automated, AI responses mocked | VERIFIED (mocked AI) |
| AC-29 | Restart recovery: interrupted runs paused and resumed without repeating completed steps; approvals decided after a restart continue the task | real process state + DB, AI mocked | VERIFIED (mocked AI) |
| AC-30 | Knowledge: watched folders, hybrid RRF search, persistent vectors; cross-language only via AI query translations | real files + SQLite; multilingual model **simulated** | VERIFIED (model simulated; see AC-46) |
| AC-31 | Research: publication dates, source checks, PDF discovery/reading, PDF/DOCX reports with clickable links | real document generation; web **simulated** | VERIFIED (web simulated) |
| AC-32 | Desktop menus/dialogs/Explorer; per-tool rules; domain lists | desktop **simulated**; policy automated | VERIFIED (simulation) |
| AC-33 | Setup wizard (hidden keys, .env only), diagnostics without secrets, Windows acceptance script dry run | automated; **PowerShell scripts not executed** | VERIFIED (Python parts only) |
| AC-34 | Optional Ollama provider: documented request shape, free, local | Ollama HTTP **mocked** | VERIFIED (mocked) |
| AC-35 | Personal-assistant workflows 1-7 end to end | AI mocked, desktop simulated, OCR/files/sandbox real | VERIFIED (mocked/simulated) |
| AC-36 | Approval continuation from persisted state across a hard restart (SIGKILL) | real server process, real Ollama adapter over HTTP, AI decisions scripted | VERIFIED |
| AC-37 | Crash recovery with side effects; no blind repeats (AUDIT-004) | real process deaths (SIGKILL, os._exit at named points) | VERIFIED |
| AC-38 | Cancellation requested vs confirmed; non-cooperative tools; effects refused after cancel; child processes killed (AUDIT-002) | real threads/processes (Linux) | VERIFIED |
| AC-39 | Untrusted code execution off by default; trusted-only labelled not isolated; test processes die with JARVIS (AUDIT-003) | real subprocesses (Linux) | VERIFIED |
| AC-40 | Objective-level outcomes from checked evidence (AUDIT-001) | automated (AI mocked) | VERIFIED |
| AC-41 | Malformed / hostile / hanging model output, wrong tools, failing plans, seeded random invariants | real server process + random tests | VERIFIED |
| AC-42 | Light profile, feature switches, lazy loading | fresh interpreter | VERIFIED |
| AC-43 | Sanitized diagnostics (planted secrets and private names) | automated | VERIFIED |
| AC-44 | First-run setup page | API automated; page in headless Chrome (fake microphone) | VERIFIED |
| AC-45 | Database: fresh, 0.3 upgrade with data, concurrent writers, killed writer | real SQLite | VERIFIED |
| AC-46 | Retrieval benchmark tooling + offline model install; baselines measured | baselines real; **real model NOT verified** | VERIFIED (tooling only) |
| AC-47 | Core workflow: documents -> cited search -> approved summary -> checked deliverable | real server process, isolated parser | VERIFIED |
| AC-48 | Operation-level completion: failures, refusals, commands and uncertain operations matched by operation identity and time (0.5.1) | automated (AI mocked) | VERIFIED |
| AC-49 | Deliverables parsed and structurally validated; format vs content separated; unverifiable criteria never counted as met (0.5.1) | real files, real parsers in the isolated worker | VERIFIED |
| AC-50 | Uncertain effects bound to resources: no repeat by another tool/argument spelling without reconciliation or a fresh approval (0.5.1) | automated + real server process (os._exit) | VERIFIED |
| AC-51 | Isolated worker memory budget independent of startup mappings; exhaustion during library loads = worker_memory_limit (0.5.1) | real child processes (Linux) | VERIFIED |
| AC-52 | Hardware detection with source and certainty; failing probes reported; GPU only when tested (0.6) | Linux probes real; Windows parsers with sample output | VERIFIED (Windows probes: W-17/W-18) |
| AC-53 | Scenario 11: six modes, custom profiles, policies at once, `.env` wins, restart, permissions unchanged, Auto rules (0.6) | automated | VERIFIED |
| AC-54 | Scenario 12: Private mode - no connection off the computer while private documents are processed; every egress point refuses and audits (0.6) | automated + socket-level monitor | VERIFIED |
| AC-55 | Scenario 15: resource pressure (RAM/CPU/battery) - background paused, new tasks limited, busy refusal, idle unloads, running task untouched (0.6) | injected samples | VERIFIED (simulation) |
| AC-56 | Voice server: local "Hey JARVIS", AR/DE/EN activation phrases, offline speech output, mute, stream security, hands-free local-only (0.6) | real models on **synthetic** speech (eSpeak NG) | VERIFIED (synthetic voice) |
| AC-57 | Voice browser logic: VAD, noise tracking, end of speech, pre-roll, barge-in, silence timeout, sentences; real speech levels (0.6) | Node test runner on the real module | VERIFIED |
| AC-58 | Scenario 3 building blocks: monitor/window capture, exclusions and sensitive regions masked before OCR, local description, comparison, owner-started watch (0.6) | fake capture + real Tesseract | VERIFIED (capture simulated) |
| AC-59 | Desktop: tray menu, hotkeys (conflicts reported), quick window, shared STOP (0.6) | fakes + pystray dummy backend | VERIFIED (simulation) |
| UI-05 | 0.6 UI: hands-free in Chrome with a fake microphone playing eSpeak audio (wake word -> end of speech -> command -> spoken reply), mute; screen panel (monitors, exclusions, watch banner, STOP inside the dialog); quick window; setup mode step | headless Chrome (`scripts/ui_check.py`, 39 checks in total) | VERIFIED |
| UI-03 | 0.4 UI: approval → continuation, report + download, pause → Continue, per-tool rules, Arabic RTL, mobile | headless Chrome (`scripts/ui_check.py`) | VERIFIED |
| UI-04 | 0.5 setup page: hint in main UI, offline choice saved, microphone (fake device), folder, desktop check, Arabic RTL, finish | headless Chrome (`scripts/ui_check.py`, 19 checks in total) | VERIFIED |
| MAN-01 | Live Gemini call with the owner's key | `pytest -m live` | **PENDING (owner)** |
| MAN-02 | Real Arabic/German speech recognition quality | microphone + Chrome/Edge | **PENDING (owner)** |
| MAN-03 | TTS voices on Windows | Settings → Voice → Test | **PENDING (owner)** |
| MAN-04 | Local Whisper with a real model | `pip install -e ".[voice]"` | **PENDING (owner)** |
| MAN-05 | Windows install, restart, screen reader | docs/WINDOWS_SETUP.md | **PENDING (owner)** |
| MAN-06 | Windows desktop backend: list windows, launch VS Code with a folder, focus/minimize | see below | **PENDING (owner)** |
| MAN-07 | Overlay STOP window appears during automation and stops it | see below | **PENDING (owner)** |
| MAN-08 | Screenshot of the active window + OCR (Tesseract or Windows OCR) | see below | **PENDING (owner)** |
| MAN-09 | Browser with the Microsoft Edge channel | see below | **PENDING (owner)** |
| MAN-10 | Sandbox on Windows (Job Object limits; Python-only network block) | see below | **PENDING (owner)** |
| MAN-11 | Live web search (Wikipedia, or Gemini 2.5 grounding with your key) | see below | **PENDING (owner)** |
| MAN-12 | Live cloud screenshot analysis with your key | see below | **PENDING (owner)** |
| MAN-13 | install.ps1, start.ps1, stop.ps1, configure.ps1, diagnose.ps1 on Windows | docs/WINDOWS_SETUP.md | **PENDING (owner)** |
| MAN-14 | `scripts\windows_acceptance.py` (W-01 … W-15) | see below | **PENDING (owner)** |
| MAN-15 | A real multi-step task with Gemini (plan → approvals → continuation → report) | see below | **PENDING (owner)** |
| MAN-16 | Optional: Ollama with a local model | see below | **PENDING (owner)** |
| MAN-17 | Optional: multilingual search model (AR ↔ DE) | see below | **PENDING (owner)** |
| MAN-18 | GitHub Actions `ci` workflow on windows-latest (first real Windows run) | push the repository | **PENDING (owner)** |
| MAN-19 | Real multilingual retrieval measured (`verify_embeddings.py` with the model) | CI job `embeddings` or offline install | **PENDING (owner)** |
| MAN-20 | Setup page on the laptop: real microphone, Gemini key test, desktop check | `start.ps1` | **PENDING (owner)** |
| MAN-21 | "Hey JARVIS" with your voice and microphone | see 0.6 table | **PENDING (owner)** |
| MAN-22 | Scenario 1: hands-free conversation, interrupt, language switch | see 0.6 table | **PENDING (owner)** |
| MAN-23 | Activation phrases in Arabic/German with local Whisper | see 0.6 table | **PENDING (owner)** |
| MAN-24 | Speech output (eSpeak, Windows voices), speaker selection | see 0.6 table | **PENDING (owner)** |
| MAN-25 | Scenario 11/15 on the laptop: modes, measured cost, real pressure | see 0.6 table | **PENDING (owner)** |
| MAN-26 | Scenario 12 on the laptop with the network connected | see 0.6 table | **PENDING (owner)** |
| MAN-27 | Screen on Windows: monitors, window, exclusions, regions, watch, display scaling | see 0.6 table | **PENDING (owner)** |
| MAN-28 | Tray icon, global hotkeys, quick window | see 0.6 table | **PENDING (owner)** |

## Final acceptance scenario — manual run (after MAN-01)
1. `.env`: Gemini key, `JARVIS_PROVIDER=gemini`. Start JARVIS, open Chrome/Edge.
2. Memory → add preference "أفضّل الردود القصيرة" and tick "Cloud AI may use this".
3. Settings → Voice: engine browser (on-device) or local_whisper; read replies aloud: after voice input.
4. Press 🎤, say: "ذكرني بمراجعة مادة التكامل غدًا الساعة العاشرة" (or German: "Erinnere mich morgen um 10 Uhr an die Statistik-Prüfung").
5. Expect: Personal assistant agent, `create_task` ok with due date, memory used, Arabic/German spoken reply.
6. Tasks shows the reminder; Memory → category task shows "Created task …"; Audit shows voice_input →
   agent_route → memory_retrieval → provider_call (gemini, EXTERNAL) → tool_call → agent_run → memory_write.

## 0.3 manual verification on Windows (MAN-06 … MAN-12)
Prerequisite: installed as in docs/WINDOWS_SETUP.md with `.[dev,browser,windows]`, JARVIS running, a test folder
such as `C:\Users\<you>\Documents\jarvis-test` authorized as **read-write** (Files → Add folder).

Offline (fake provider) commands are exact; the steps marked *Gemini* need a real model because the fake
provider only understands the fixed grammar in docs/COMMAND_GRAMMAR.md.

| ID | Steps | Expected |
|---|---|---|
| MAN-06 | Permissions → DESKTOP_CONTROL = ask. Chat: `open vscode: jarvis-test` → approve. Then `list windows`. *Gemini:* "minimize the VS Code window", "bring VS Code to the front" → approve each | VS Code opens on the folder and the reply says *verified*; the window list shows it; minimize/focus act on it |
| MAN-07 | While MAN-06 runs, watch the top edge of the screen | small red **STOP JARVIS** window while a desktop session is active; clicking it (or the UI STOP button, Ctrl+Alt+S, or the mouse in the top-left corner during automation) stops everything; the banner shows *Emergency stop* until **Re-arm** |
| MAN-08 | Open a window with an error message. Chat: `screenshot` → approve (or Computer → Capture now) | Computer dialog shows the redacted screenshot, OCR text and detected errors; the file is removed after `JARVIS_SCREENSHOT_RETENTION_HOURS` |
| MAN-09 | `.env`: `JARVIS_BROWSER_CHANNEL=msedge`. *Gemini:* "open https://de.wikipedia.org/wiki/Augsburg in the browser and summarize it" | a separate Edge window with JARVIS's own profile (none of your bookmarks/passwords); summary cites the URL |
| MAN-10 | Authorize a small Python project with tests. Chat: `run tests: <folder label>` → approve | tests run in `data\sandbox\…`; result and limits shown; the report states `python_socket_guard` (not OS-level network isolation) |
| MAN-11 | Chat: `research: Technische Hochschule Augsburg` (Wikipedia, default). Optional: `JARVIS_SEARCH_PROVIDER=gemini` with a free-tier key and `gemini-2.5-flash` | sources with URL and retrieval time; with Gemini, grounding requests count against the daily budget |
| MAN-12 | *Gemini:* "take a screenshot of the active window and ask the cloud AI what the error means" → approve the capture, then the **external transfer** | only the redacted, downscaled image is sent; Audit shows `external_transfer` |

Report results (and anything odd) back; failures become the first tasks of the next session.

## 0.4 manual verification on Windows (MAN-13 … MAN-17)
| ID | Steps | Expected |
|---|---|---|
| MAN-13 | Fresh folder: `powershell -ExecutionPolicy Bypass -File .\install.ps1 -Shortcut` → answer the wizard → `.\start.ps1` → browser opens → `.\stop.ps1` → `.\start.ps1` again → `.\diagnose.ps1` | no administrator prompt (except an optional Tesseract installer); `/health` OK; stop leaves no `python.exe` of JARVIS in Task Manager; diagnostics file without keys |
| MAN-14 | `.venv\Scripts\python scripts\windows_acceptance.py` (answer y to the steps you accept) | report `data\windows-acceptance-*.md`, ideally all PASS; send it back |
| MAN-15 | Gemini active. Add your study folder (cloud AI may read: your choice). Ask: "Finde meine Vorlesungs-PDFs zu Statistik, vergleiche sie und schreibe einen Lernbericht auf Deutsch und Arabisch als DOCX." Approve the document | Timeline shows the model's plan; after Confirm the task continues without a new message; report lists `jarvis-output/...docx`; the DOCX opens in Word with right-to-left Arabic |
| MAN-15b | During a long task press **Pause**, then **Continue**; during another, run `stop.ps1`, `start.ps1`, then **Continue** | paused / interrupted runs continue; completed steps are not repeated |
| MAN-16 | Install Ollama, `ollama pull qwen3:4b` (or another tool-capable model), wizard → 3, ask "Erstelle eine Aufgabe: Statistik lernen" | task created; provider badge `ollama`, external false; slow but working (small models may pick tools less reliably) |
| MAN-17 | `install.ps1 -Embeddings`, `JARVIS_EMBEDDINGS=local`, restart, re-index a folder with a German PDF, search in Arabic (Files → search) | first use downloads the model once; the German PDF is found; `http://127.0.0.1:8000/api/capabilities` shows `knowledge.embeddings.active: true` |

## 0.5 manual verification (MAN-18 ... MAN-20)
| ID | Steps | Expected |
|---|---|---|
| MAN-18 | Create a (private) GitHub repository, push the JARVIS folder (the repository has no `.env`, no `data\`), open *Actions* | job `windows` green; artifact `windows-evidence` contains test-results.xml, windows-acceptance.md, measurements-windows.json and a diagnostics zip |
| MAN-19 | *Actions* -> `ci` -> *Run workflow* with `embeddings = true` (or EMBEDDINGS.md, offline route) | `embeddings-report.json`: `semantic_retrieval_verified` and the cross-language Recall@5 of the dense model |
| MAN-20 | `start.ps1` -> setup page: Gemini key -> "Saved - OK"; microphone -> "Microphone works"; add a folder; "Try it" -> Notepad opens | each step green; `.env` contains the key; the key is never shown again |

## 0.6 manual verification (MAN-21 ... MAN-28)
Prerequisite: `install.ps1 -Voice -HandsFree` (local Whisper, wake word, eSpeak, tray), JARVIS started with
`start.ps1`, Chrome or Edge. Also run `scripts\windows_acceptance.py` (now W-01 ... W-22) and send the report.

| ID | Steps | Expected |
|---|---|---|
| MAN-21 | Top bar: **Hybrid**. Settings -> Voice -> Hands-free button: *Wait for "Hey JARVIS"*. Press 🎧. Say "Hey JARVIS" 20 times at normal distance (pause in between); then leave it running for 30 min while you talk normally or a TV plays | ≥ 17 of 20 activations (indicator changes to "Listening"); false activations in 30 min noted (target ≤ 1). If too many: raise `JARVIS_WAKE_THRESHOLD` |
| MAN-22 | Hands-free *Listen right away*, loudspeakers (not headphones). Ask in Arabic "ما هي عاصمة ألمانيا؟ واشرح تاريخها" ; while JARVIS answers, interrupt in German: "Stopp, erzähl mir lieber über München" | speech output stops within about half a second of you talking; the German question is answered in German; Settings -> Voice shows end-of-speech and interrupt times |
| MAN-23 | Hands-free *Wait for an activation phrase*. Say "يا جارفس، ما الوقت؟" and "Hallo JARVIS, wie spät ist es?" | each is recognised, the command after the name is sent; nothing is sent when you talk without the name |
| MAN-24 | Settings -> Voice -> Speech output: eSpeak NG, then Windows voices; *Test* in AR/DE/EN; choose another speaker (if you have one) | understandable in each language (Arabic Windows voice only if installed); output on the chosen speaker for eSpeak/Windows voices |
| MAN-25 | System dialog: switch Eco -> Light -> Hybrid -> Power -> Auto; note the comparison table; run `scripts\measure.py --profile light` and `--profile hybrid`; open many browser tabs or a large program until RAM > 85 % | Permissions page unchanged after every switch; Auto names its reasons; under pressure the top bar shows the notice, background indexing pauses, a second task waits/"busy"; back to normal afterwards |
| MAN-26 | Network connected, Gemini configured. Top bar: **Private**. Add a folder with a private document, ask for a summary and also "search the web for ..." | the summary is produced by a local model (Ollama) or refused honestly; web search refused with "private mode"; Audit shows `egress_blocked`, no `provider_call` marked EXTERNAL; Windows Resource Monitor -> Network: python.exe of JARVIS only on 127.0.0.1 |
| MAN-27 | Second monitor (if any). Computer -> *What to capture*: each monitor; then *Active window*. Open your password manager on screen and capture *All screens*. Add a sensitive region over your clock. Start *Watch the screen* "an error appears", then cause an error dialog (e.g. open a missing file in Notepad). Repeat at 125 %/150 % display scaling | correct monitor content; the password manager is black and its text absent; the region is black; the watch ends with "it happened"; window rectangles match at all scalings |
| MAN-28 | After start, check the notification area; right-click the JARVIS icon; press Ctrl+Alt+J, Ctrl+Alt+M, Ctrl+Alt+End (then **Re-arm** in the dashboard) | menu with modes (current one ticked), mute, STOP; Ctrl+Alt+J opens the small quick window; Ctrl+Alt+M toggles the microphone mute (tooltip says so); Ctrl+Alt+End stops everything; System dialog lists the hotkeys as active or "taken by another program" |

## 0.7.0 manual verification (MAN-30 ... MAN-33)
Automated criteria AC-61 ... AC-67 are listed by `scripts/acceptance.py`. They use imitations of the services, a
simulated desktop and real child processes on Linux; these manual checks are the first real ones.

| ID | Steps | Expected |
|---|---|---|
| MAN-30 | For each service you use, follow [INTEGRATIONS.md](INTEGRATIONS.md): Integrations -> switch on, settings, secrets, **Connect** (Google/Microsoft), **Test connection**; ask JARVIS for one read ("show my unread mails") and one write ("draft a reply ...") | consent page of the provider; test shows your account; the read asks first (scope default), the write shows recipients/subject/text before anything is sent; report each service as live-verified or the exact error |
| MAN-31 | Save a GitHub token, restart JARVIS, run *Test connection*; open Windows *Credential Manager -> Windows Credentials* | the token survives the restart; an entry `jarvis:github:token` exists; the dashboard never shows the value |
| MAN-32 | Extensions -> Add MCP server: program `npx`, arguments `-y`, `@modelcontextprotocol/server-filesystem`, `C:\Users\<you>\Documents\jarvis-test` (network *allowed* for the first download). Switch on, **List tools**, approve `list_directory`. Ask JARVIS to list that folder; during a slow call press STOP; switch to **Private** | the call asks first and shows the arguments; STOP ends the server (Task Manager: no node.exe left); Private stops it and shows "blocked (Private mode)" |
| MAN-33 | Computer -> apps: `GET /api/computer/apps/discover` or the dashboard list; add one suggestion. Type text into Notepad without saving and ask "close Notepad"; then "open Notepad, type hello and press ctrl+s" and press STOP during it | Start Menu and Store apps appear (no terminals); closing reports the *save changes?* dialog and leaves it to you; the sequence shows all steps once, stops on STOP |

## Acceptance scenarios in scope of 0.6.0 (spec section 58)
Format required by the specification. "Simulated" means a stand-in was used; real-world verification needs the
manual steps.

### Scenario 1 - Natural conversation (voice activation, Arabic question, interrupt, continue in German)
- **Expected**: wake word or activation phrase starts listening; the Arabic question is answered in Arabic; talking
  over the answer stops it; the German follow-up is answered in German.
- **Actual (build environment)**: in Chrome with a fake microphone playing eSpeak audio, "Hey JARVIS" was detected
  by the real model, end of speech after 900-920 ms, the command was sent and the reply spoken (first audio 48-56 ms
  with eSpeak). Barge-in and language switching verified in unit tests only.
- **Environment**: Linux container, headless Chrome, uvicorn on 127.0.0.1.
- **Real components**: wake-word models and inference, AudioWorklet capture/resampling, WebSocket stream, VAD,
  eSpeak synthesis, playback, chat API. **Simulated**: microphone (file), speech recognition (scripted words -
  Whisper model download is blocked here), the AI model (scripted).
- **Evidence**: `ui_check` voice checks, AC-56, AC-57. **Limitations**: no human voice, no acoustic echo.
- **Manual**: MAN-21, MAN-22, MAN-23.

### Scenario 3 - Intelligent screen assistance (recognize an error on screen, explain, propose a solution)
- **Expected**: JARVIS captures what the owner asks for, recognizes the error, explains it and proposes a fix.
- **Actual**: errors on a captured screen (tracebacks and EN/DE/AR error messages) are recognized locally with real
  OCR and listed in the structured description; dialogs come from UI Automation (simulated). The explanation and
  proposal come from the AI model (mocked here; real with a Gemini key).
- **Real**: OCR, error detection, comparison, masking. **Simulated**: screen capture (fake image), UI Automation,
  the AI model. **Evidence**: AC-58, AC-20/21 (0.3). **Limitations**: Windows capture and DPI untested.
- **Manual**: MAN-27, MAN-12 (cloud explanation with your key).

### Scenario 11 - Mode switching
- **Expected**: switching among all six modes applies each mode's resource policy; security permissions never
  change automatically.
- **Actual**: every built-in mode applies its values at once (watcher interval, task slots, worker limits, model
  idle times, Ollama context, voice allowances); scopes/approvals/folders compared before and after each switch are
  identical; Auto never touches privacy or Private; `.env` values win.
- **Real**: mode manager, settings application, persistence. **Simulated**: hardware readings for Auto.
- **Evidence**: AC-53, `ui_check` (mode bar, setup step). **Limitations**: GPU-related values recorded only.
- **Manual**: MAN-25.

### Scenario 12 - Private mode
- **Expected**: no unauthorized cloud request while private documents are processed.
- **Actual**: a socket-level monitor saw **no** connection attempt to anything but loopback while a private document
  was indexed, searched and summarized and the model tried web search, page fetch, browser and a cloud provider;
  each refusal is audited; a running task pauses rather than switching provider.
- **Real**: all JARVIS code paths and the socket layer. **Simulated**: the AI model (scripted), cloud endpoints
  (never reached). **Evidence**: AC-54. **Limitations**: protects JARVIS's own requests, not other programs; no OS
  firewall rule.
- **Manual**: MAN-26.

### Scenario 13 - Emergency cancellation (extended in 0.6)
- **Expected**: STOP from anywhere ends work; nothing prohibited happens afterwards.
- **Actual**: the 0.5 two-phase stop (AC-38) is now one shared function used by the dashboard, the quick window,
  the tray and the hotkey; it also ends a screen watch; STOP is reachable inside every dialog.
- **Real**: shared stop, dialog STOP strip (Chrome). **Simulated**: tray click and hotkey (fakes).
- **Evidence**: AC-38, AC-59, `ui_check`. **Manual**: MAN-28 (Ctrl+Alt+End, tray STOP).

### Scenario 15 - Resource pressure
- **Expected**: low RAM, high CPU or low battery lead to adaptive behaviour.
- **Actual**: injected samples drive elevated/critical levels: background indexing pauses (except Power), task
  slots drop to one, waiting requests are refused with "busy" after the bounded wait, a local Ollama model is
  unloaded at critical, idle models are unloaded per mode, everything resumes when pressure ends; a running task
  is never interrupted.
- **Real**: resource manager, slots, watcher pause, real sampling on Linux. **Simulated**: the pressure values.
- **Evidence**: AC-55. **Limitations**: no real memory exhaustion was produced. **Manual**: MAN-25.
