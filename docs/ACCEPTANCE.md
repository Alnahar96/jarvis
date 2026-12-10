# Acceptance checklist — milestones 0.2 + 0.3

Automated part: `.venv\Scripts\python scripts\acceptance.py` (runs the full offline suite + live process demo
and prints this checklist with real results). Evidence types: **automated** = real code paths, no network;
**mocked** = provider HTTP / speech engine replaced by scripted fakes; **simulated** = desktop backend replaced by
`MockDesktop`; **real integration** = real program in the Linux build workspace (Tesseract, Xvfb, Chrome,
Playwright, Linux namespaces); **manual** = needs the owner's machine. A simulated or mocked result is not a
real-world verification on Windows.

| ID | Criterion | Evidence | Result (2026-12-10, build workspace) |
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
| MAN-01 | Live Gemini call with the owner's key | `pytest -m live` | **PENDING (owner)** |
| MAN-02 | Real Arabic/German speech recognition quality | microphone + Chrome/Edge | **PENDING (owner)** |
| MAN-03 | TTS voices on Windows | Settings → Voice → Test | **PENDING (owner)** |
| MAN-04 | Local Whisper with a real model | `pip install -e ".[voice]"` | **PENDING (owner)** |
| MAN-05 | Windows install, restart, screen reader | docs/WINDOWS.md | **PENDING (owner)** |
| MAN-06 | Windows desktop backend: list windows, launch VS Code with a folder, focus/minimize | see below | **PENDING (owner)** |
| MAN-07 | Overlay STOP window appears during automation and stops it | see below | **PENDING (owner)** |
| MAN-08 | Screenshot of the active window + OCR (Tesseract or Windows OCR) | see below | **PENDING (owner)** |
| MAN-09 | Browser with the Microsoft Edge channel | see below | **PENDING (owner)** |
| MAN-10 | Sandbox on Windows (Job Object limits; Python-only network block) | see below | **PENDING (owner)** |
| MAN-11 | Live web search (Wikipedia, or Gemini 2.5 grounding with your key) | see below | **PENDING (owner)** |
| MAN-12 | Live cloud screenshot analysis with your key | see below | **PENDING (owner)** |

## Final acceptance scenario — manual run (after MAN-01)
1. `.env`: Gemini key, `JARVIS_PROVIDER=gemini`. Start JARVIS, open Chrome/Edge.
2. Memory → add preference "أفضّل الردود القصيرة" and tick "Cloud AI may use this".
3. Settings → Voice: engine browser (on-device) or local_whisper; read replies aloud: after voice input.
4. Press 🎤, say: "ذكرني بمراجعة مادة التكامل غدًا الساعة العاشرة" (or German: "Erinnere mich morgen um 10 Uhr an die Statistik-Prüfung").
5. Expect: Personal assistant agent, `create_task` ok with due date, memory used, Arabic/German spoken reply.
6. Tasks shows the reminder; Memory → category task shows "Created task …"; Audit shows voice_input →
   agent_route → memory_retrieval → provider_call (gemini, EXTERNAL) → tool_call → agent_run → memory_write.

## 0.3 manual verification on Windows (MAN-06 … MAN-12)
Prerequisite: installed as in docs/WINDOWS.md with `.[dev,browser,windows]`, JARVIS running, a test folder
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
