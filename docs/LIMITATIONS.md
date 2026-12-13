# Known limitations and outstanding blockers (0.7.0)

## Outstanding blockers (need the owner)
1. **Not run on Windows.** Built and tested on Linux (Python 3.12.3). The PowerShell scripts were **not executed**
   (no PowerShell in the build workspace; installing it was not permitted). The Windows desktop backend, STOP
   overlay, Windows OCR, Job Object limits, process-tree kills by `taskkill`, the Edge channel and the Windows CI
   workflow are implemented but **untested**. First real run: push to GitHub (CI) and MAN-13/MAN-14.
2. **No live provider verification.** No API keys; Gemini/OpenAI/Ollama were verified against documented request
   formats with mocked HTTP and a local server that implements the Ollama API. Real planning quality, how often a
   real model declares deliverables/criteria, and how it reacts to the plan nudge are untested (MAN-15, MAN-16).
3. **No live web search** (workspace proxy).
4. **No real speech evaluation.** 0.6 voice was tested with synthetic speech (eSpeak NG) and a fake microphone in
   Chrome; no human voice, no real microphone, speakers or echo (MAN-21 ... MAN-24).
5. **Multilingual embedding model not verified.** Hugging Face is blocked here (HTTP 403). Measured baselines show
   that without the model JARVIS has no cross-language retrieval except AI-written query translations
   (docs/EMBEDDINGS.md, MAN-19).

6. **No connector verified with a real account** (0.7.0). All 13 connectors were tested against local imitations
   of their APIs. Real OAuth consent screens, scopes, tenant policies, rate limits and API changes are untested
   (MAN-30). A free, unauthenticated GitHub check exists (`JARVIS_LIVE_TESTS=1 pytest tests/test_live_integrations.py`)
   but could not run here: the build machine's network proxy answers for api.github.com itself.

## 0.7.0: integrations, extensions, workflows, desktop, documents
- **Windows Credential Manager** storage (ctypes `CredWriteW`/`CredReadW`, split above 2.5 KB) never ran (MAN-31).
  On this Linux machine no `keyring` backend exists, so secrets were held in memory in all tests.
- **OAuth on a real machine**: the redirect `http://127.0.0.1:<port>/oauth/callback` (Google) and
  `http://localhost:<port>/oauth/callback` (Microsoft) work only while JARVIS listens on that port; browsers may
  warn about `localhost` HTTP. Google "testing" apps expire refresh tokens after 7 days (Google policy).
- **Microsoft Teams** chats/channels need a work or school account and often admin consent; personal Microsoft
  accounts have very limited Teams API access.
- **Connector depth**: Gmail sends plain-text mails without attachments; Drive/OneDrive read text files only (up to
  2 MB) and create new text files only (never overwrite); SAP is a generic OData client (no typed SAP business APIs);
  Power Platform = HTTP-triggered flows + Dataverse rows (no connectors, no environments API).
- **Idempotency**: most services ignore `Idempotency-Key`; JARVIS therefore never repeats a write automatically. If a
  write's outcome is unknown (timeout, 5xx), it reports "outcome unknown" instead of guessing.
- **MCP**: tools only (no resources, prompts, sampling, elicitation). Popular community servers were not tried.
  Windows process handling (`.cmd` launchers like `npx`, `taskkill /T`) is untested (MAN-32).
- **Extensions run with the user's rights.** JARVIS controls what it passes to them and what it does with their
  answers, not what a malicious program does by itself. The network sandbox exists only on Linux; on Windows, MCP
  servers and plugins simply do not run in Private mode.
- **Process lifetime**: MCP servers are not tied to JARVIS by a kill-on-exit mechanism; if JARVIS crashes they end
  when their input closes (tested on Linux). A Windows Job Object would be stricter (not implemented).
- **Workflows**: the engine checks schedules every second and folders every 30 s while JARVIS runs; runs missed
  while JARVIS was off are not caught up (the next time is computed from "now"). Agent tasks need a working model
  provider; with the offline test model they only understand fixed commands. Long-running schedules over days were
  not observed.
- **Desktop**: app discovery, closing windows and sequences ran only against the simulated desktop and built
  shortcut files; Store app windows are hosted by `ApplicationFrameHost.exe`, so keyboard input into Store apps is
  refused unless the owner names the process (MAN-33).
- **Documents**: `edit_document` changes exact text only; Word edits keep the first run's formatting of a changed
  paragraph (mixed formatting inside one paragraph is flattened); PDF, XLSX and PPTX are read-only (generate a new
  document instead).
- **Memory**: idle RSS in Light mode rose from 61.6 MB to 67.4 MB (new modules); still far below the 150 MB target.
- **Known 0.5 quirk found during 0.7.0**: the isolated worker (0.5) uses `PR_SET_PDEATHSIG`, which Linux sends when
  the creating *thread* ends; the worker may therefore be restarted more often than necessary. Correctness is
  unaffected (it restarts on demand); not changed in 0.7.0. Not relevant on Windows.

## 0.6.0: modes, voice, screen, desktop
- **Windows paths never executed**: hardware probes (registry, `GetSystemPowerStatus`, `powercfg`,
  `EnumDisplayMonitors`/DPI), Windows voices (System.Speech), tray (pystray), global hotkeys (`RegisterHotKey`),
  the quick window as an Edge/Chrome app window, monitor and window capture with display scaling. First runs:
  W-17 ... W-22 and the Windows CI job.
- **GPU**: detected and reported, never used by JARVIS's own models (Whisper, embeddings run on the CPU). The
  modes' `gpu`, `local_models` and `vram_budget_mb` values are recorded, not enforced.
- **Auto mode** was tested with injected hardware readings; its choices on the real laptop are unverified (MAN-25).
- **Resource pressure** was simulated (injected samples); no real memory exhaustion was produced. At critical
  pressure only a local Ollama model is unloaded at once; JARVIS's own models follow the mode's idle timer.
- **Private mode** covers JARVIS's own code paths (verified at the socket layer), not other programs, the browser
  showing the dashboard, or Windows. There is no OS firewall rule.
- **Wake word**: English "Hey JARVIS" model only (CC BY-NC-SA 4.0: non-commercial). Detection quality with a real
  voice is unknown; "Hallo Jarvis" (German pronunciation) scored 0.54 on synthetic speech - borderline. Arabic and
  German names use activation phrases through local Whisper, which costs a Whisper run per utterance. Not
  available in Eco, Light and Private (mode policy). +80 MB while listening; onnxruntime stays loaded afterwards.
- **Hands-free** needs local Whisper (it never uses a cloud engine); "listen right away" closes the microphone
  after 30 s without speech. Barge-in with loudspeakers depends on the browser's echo cancellation. Mixed languages
  within one utterance are only what Whisper detects per utterance.
- **Speech output**: eSpeak NG is understandable but robotic; Windows voices for Arabic require an installed Arabic
  voice; the speaker choice does not apply to browser voices.
- **Screen**: excluded windows are found through the desktop backend's window list; without it (backend off) the
  capture says "exclusion check unavailable" and cannot hide them. A window covered by another is captured as what
  is visible on top. UI Automation in the description was tested with the simulated desktop only. The watch keeps
  frames in memory only and is limited to 30 minutes, one at a time.
- **Desktop shell**: tray and hotkeys run inside the server process (if the server hangs, so do they); hotkeys
  change only after a restart; no Windows toast notifications; no "start with Windows" option yet.
- **Not in 0.6.0** (later releases per the roadmap): integrations, plugins, MCP (0.7), advanced memory and model
  routing (0.8), scheduler, notifications, workflows (0.9), remote access (0.10).

## 0.5.1: operation matching, validation, recovery binding, worker memory
- Operation identity = tool + resources (files, folders, records, URLs, windows) or, without resources, normalized
  arguments. A retry on the same file with different text settles an earlier failure; whether the content is right
  is decided by acceptance criteria, not by the matching.
- Format validation is structural (parsers, Office Open XML parts and relationships, CRC), not rendering: a file
  that is structurally valid but that Office refuses for another reason would pass. Formats without a validator
  (e.g. images) are reported as "format not checked". Format validity never means correct content.
- Uncertain effects are bound to what JARVIS's tools change. Uploads through the web page and changes made outside
  JARVIS are not gated. Operations recorded by 0.5.0 and executed directly (not via an approval) are bound only to
  the files their effect log names. The binding is deliberately broad (a folder covers its contents; any desktop
  input after an uncertain desktop action), so the owner may be asked more often than strictly needed.
- Desktop and browser effects cannot be reconciled from outside; after an interruption they always need the owner.
- The isolated worker's memory budget is enforced on Linux/POSIX only (RLIMIT_AS on top of the startup mappings);
  on Windows this worker has no memory cap. The exact failure the reviewer saw (`worker_error`) was not reproduced
  byte-for-byte; the mechanism was (see REVIEW_0_5_1.md).

## 0.5: outcomes, crash recovery, cancellation
- An outcome is COMPLETED only from checkable evidence. A request without named files, without a plan and with one
  strongly verified change is COMPLETED on the basis "verified actions" (the report says so). Content quality of a
  deliverable is not judged (existence, format, freshness, optional expected text only).
- Requested file names are recognised from phrases ("save it as", "speichere als", "احفظه باسم", ...); other
  phrasing is not detected - a plan with deliverables covers it.
- Desktop input, browser actions and external requests cannot be verified after a crash: they are reported as
  "unknown" and repeating them needs a fresh approval.
- A Python thread cannot be killed. A tool thread stuck in a blocking call keeps running until the call returns; it
  can no longer change anything through JARVIS code, and its task shows "stopping" until it ends. Work that can hang
  in third-party code (document parsing, test runs) runs in separate processes that are killed.
- The effect gate covers JARVIS's own code paths. A third-party library that writes files on its own inside a tool
  thread would not be gated (none is known; parsing runs in the isolated process).
- A crash in the instant between creating an approval and the end of that round can leave a pending approval that a
  later resume does not link to its call (it can still be decided in the UI).

## Code execution
- Off by default. `trusted_only` runs fixed templates (`pytest`, `unittest`, `compileall`, `npm test`) for folders
  marked "trusted code" only, after approval - **not isolated**: the code runs with your user rights, can read your
  files and, on Windows, use the network.
- Windows: the Job Object is assigned right after the process starts; a child started in that instant is outside the
  job (the tree is also killed by PID).
- Proposed code changes are kept in memory until applied; they are lost when JARVIS restarts.

## Files
- "Search by meaning" uses the local hashing embeddings (morphological, character n-grams): it finds related
  word forms across files but not synonyms or translations. Cross-language questions ("Arabic question, German
  PDF") need a real model, which only sees authorized excerpts.
- Local summaries are extractive (key sentences, terms, deadlines, tables); fluent summaries and translations
  need a real model and a folder marked "cloud AI may read".
- Table detection in PDFs is heuristic (aligned text); complex tables may come out as plain text.
- OCR quality depends on scan quality; Arabic OCR with Tesseract is usable for clean print, poor for handwriting.
- Background watching is polling-based (light profile every 900 s, standard 300 s; time-budgeted passes) and only for folders marked
  "watch"; very large folders may need several passes after big changes.
- Without a real model or the optional multilingual model, an Arabic query does not find a German-only document.
- Deleting uses the OS recycle bin; restoring from it is manual (JARVIS shows what to restore).
- Files larger than `JARVIS_FILE_MAX_MB` (50 MB) and indexes beyond `JARVIS_INDEX_MAX_FILES` (5000) are skipped.

## Computer control and screen
- Desktop control exists only on Windows; Linux/macOS run without it (honest "unavailable" replies).
- Windows blocks input into elevated (administrator) windows from a normal process; JARVIS does not bypass it.
- Window verification checks titles/process names; apps with unusual window titles may report `not_verified`
  even though they started (never reported as done).
- Screenshot redaction blacks out OCR-recognized lines that look sensitive (keys/credentials, e-mail addresses,
  IBANs, long digit sequences, values after labels such as password/Passwort/PIN/token) plus password fields
  that UI Automation reports. Text OCR cannot read is not redacted. Images, tiny fonts and unusual fonts may stay visible.
- No continuous screen watching or automatic UI-state polling (by design).
- Mouse clicks by coordinates are less reliable than UI Automation; DPI scaling on Windows is untested.

## Web and browser
- Free search is Wikipedia only (DE/EN/AR). Wikimedia rate-limits anonymous API clients (2026 policy); set
  `JARVIS_WEB_CONTACT` for a policy-compliant User-Agent with higher limits. General web search needs Gemini grounding (gemini-2.5-flash/-lite on
  the free tier; not Gemini 3 on the free tier), a self-hosted SearXNG, or Brave (billable, off by default).
- Pages that need JavaScript are read by the controlled browser, not the fetcher.
- Sites with CAPTCHAs or bot challenges are reported, never solved.
- With a system HTTPS proxy, DNS-rebinding protection relies on the proxy.

## Orchestration / execution engine
- Runs never resume automatically after a restart: they wait as "paused (interrupted)" until you press Continue.
- A run continues with the provider family that started it; switching provider mid-task is unsupported.
- With the offline grammar there is no continuation after approvals (nothing to plan with); decisions settle the run.
- Loop protection is heuristic: a legitimately repeated identical action (e.g. pressing the same button twice) is
  refused - the model must vary arguments or you run the second step yourself.
- Default routing is keyword-based (`rules`); ambiguous requests go to the Personal Assistant.
- No streaming: the timeline refreshes by polling while a request runs; a request stays open until the run pauses,
  waits for approval or ends (default deadline 120 s per request).

## Unchanged from 0.2
- Free-tier quotas are per Google project and only visible in AI Studio; JARVIS's limits are local estimates.
- Cost figures are list-price estimates (`app/providers/pricing.py`), not bills.
- Reminders have no notifications while JARVIS is closed (no background execution).
- Sensitive-data detection is heuristic (EN/DE/AR); it errs towards asking.
- Same-user local processes are trusted; the database is not encrypted at rest (see THREAT_MODEL.md).
- Screen-reader testing has not been done.
- Firefox has no SpeechRecognition; use Chrome/Edge or local Whisper.
