# JARVIS user guide (0.7.0)

JARVIS runs on your computer at `http://127.0.0.1:8000` (start it with `start.ps1`). You talk to it in English,
German or Arabic; the interface language is switched top right (EN / DE / ع). The first start opens the **setup
page** (`/setup`): choose the AI, test the microphone, add folders, check computer control, pick the operating mode.

## 1. How a task works
1. You write (or say) what you want: *"Find my statistics lecture PDFs, compare them and write a study report in
   German and Arabic."*
2. JARVIS picks a specialised agent, recalls relevant memories and - with a real AI model - writes a short **plan**
   (Timeline tab → *Task plan*).
3. It works step by step with tools. Reading your authorized folders or the web happens directly; anything that
   changes something, controls the computer, runs code or sends your data to a cloud service **asks you first**.
4. An approval card shows exactly what will happen (file list, diff, command, text). **Confirm** or **Cancel**. The
   task then **continues by itself** with the real result - you do not have to ask again.
5. At the end you get an answer, a **report** (Timeline tab) and a **checked outcome**. JARVIS checks the result
   itself - the files you asked for exist, have the right format and were written by this task; the plan's criteria
   hold - and writes one of:
   | Outcome | Meaning |
   |---|---|
   | completed (checked) | everything that could be checked was checked and holds |
   | partially completed | something worked, but a requested file, plan step or action is missing (listed under "Open") |
   | not achieved | nothing towards the goal succeeded |
   | blocked | it needs you: an approval was refused or expired, a permission is off, a folder is not authorized |
   | not verifiable | something happened whose effect JARVIS cannot check (e.g. typed text) - look yourself |
   | cancelled | you stopped it |
   The AI's own words never decide this. Tip: name the file you want ("... save it as summary.pdf") - then JARVIS
   can check it. "Checked" means: the file exists, was written by this task and is a well-formed file of its type
   (a PDF opens, a Word file has its document part); it does **not** mean the content is right - read it. Anything
   JARVIS cannot check itself is listed under "check yourself".

**Pause / Continue / Cancel** are in the Timeline tab. A task also pauses by itself when a request takes too long or
reaches its step limit, when the AI service does not answer, or when JARVIS was restarted - press **Continue**.
The red **STOP** button (or `Ctrl+Alt+S`) stops all automation; re-arm it from the banner. Cancel and STOP first block
every further change at once, then wait until running work has really ended - meanwhile the task shows **stopping**.

**After a crash or power cut** JARVIS checks what really happened to the interrupted actions: finished file changes
are not repeated, unfinished ones are reported, and anything it cannot check (typed text, browser clicks) is never
repeated without a new approval card that says *"May already have happened before an interruption"*. This also
applies when the AI tries to do the same thing another way (another tool, the same file written differently): the
card then says *"Changes something an interrupted action may already have changed - check first"*. Look at the file
or folder first, then approve or reject.

Offline (no AI service) only fixed commands work - type `help`, `hilfe` or `مساعدة` (e.g. `find files: Klausur`,
`organize: inbox`, `research: Augsburg`).

## 2. Files and your knowledge
- **Files → Add folder**: nothing is readable until you add a folder. Choose *read-only* or *read-write*, and
  whether a cloud AI may read its contents (off by default: then only file names and local summaries are used).
- **Watch for changes**: JARVIS re-indexes new, changed and deleted files in that folder in the background
  (light profile: every 15 minutes), locally.
- Search finds files by name, extension, words and similar word forms, and cites **file + page/slide/sheet**. Across
  languages (an Arabic question, a German script) it works only when the AI adds translated search words; the
  optional multilingual model would do it locally but is **not verified yet** ([EMBEDDINGS.md](EMBEDDINGS.md)).
- Ask about documents: *"Was sind die Abgabefristen in meinen Uni-Unterlagen?"*, *"Compare Skript.pdf and
  Folien.pptx"*, *"لخّص Datenbanken.pdf بالعربية"*.
- Organize: *"Find duplicates in Downloads and propose a folder structure"* → you see the full plan → Confirm.
  Every change is journaled: **Files → History → Undo**. Deleted files go to the Windows recycle bin.
- Reports: generated PDF/DOCX/CSV/Markdown files land in `jarvis-output` (download from the report card).

## 3. Internet research
*"Research the current state of WebAssembly outside the browser and write a cited PDF report."* JARVIS searches
(Wikipedia by default - free; Gemini web grounding with your key), reads the pages and linked public PDFs, records
URL, retrieval time, publication date (when the page declares one) and a hash, and checks HTTPS, status and overlap
between independent sites. The source list in the report has clickable links. These checks concern *where* a claim
comes from, not whether it is true - read the cited passages for important decisions. Pages asking for a CAPTCHA
are reported, never solved.

## 4. Computer control (Windows)
Off until you allow it: **Permissions → DESKTOP_CONTROL → ask**. Then: *"Open VS Code with my project folder"*,
*"Read the menu of the Notepad window"*, *"Which dialog is open?"*, *"Show report.pdf in Explorer"*. Every keystroke,
click and menu action is approved individually and shows the exact text. JARVIS only controls apps on your allowlist
(Computer → Apps), never terminals, password managers, security prompts or administrator windows, and a red
**STOP JARVIS** bar is visible while it acts. Screenshots are taken only when you ask, OCR runs locally, and a
screenshot goes to a cloud AI only after a separate approval.

## 5. Developer help
*"Inspect my project code/demo, find problems and fix them."* → analysis, issue list, a proposed change as a diff →
Confirm → the change is applied with a backup. JARVIS never pushes or publishes code.

Running a project's tests is **off by default**, because there is no safe sandbox for code you did not write. If you
want it for your own code: set `JARVIS_CODE_EXECUTION=trusted_only` in `.env` and tick **Trusted code** for that folder
in Files. Every run asks first and the card says plainly: *not isolated - runs with your user rights*.

## 6. Permissions in one screen
**Permissions**: 11 capabilities (*off / ask / allow*), **per-tool rules** (make a single tool *always ask* or
*off*), the emergency stop, and the action history. Nothing there can loosen JARVIS's built-in safety rules.

## 7. AI providers and costs
| Provider | Cost | Where your text goes |
|---|---|---|
| Offline (fake) | free | nowhere |
| Gemini free tier | free within Google's limits | Google; free-tier prompts may be used to improve Google's products |
| Ollama (local model) | free | stays on your PC (local URL) |
| OpenAI | paid per request (needs `JARVIS_ALLOW_PAID_USAGE=true` + daily limit) | OpenAI (sent with store=false) |

JARVIS never switches to a paid provider by itself; daily request/token/cost limits stop cloud calls. An AI
subscription (Gemini app, ChatGPT Plus) does **not** include API access.

## 8. Operating modes, optional features, diagnostics
JARVIS starts in **Light** mode (for a 16 GB laptop without a graphics card). The mode selector in the top bar
switches between Eco, Light, Hybrid, Power, Private and Auto; the **System** button next to it shows what each mode
does, the detected hardware and current resource use. **Private** means nothing leaves the computer - the badge
"private" in the top bar shows it. Details: [OPERATING_MODES.md](OPERATING_MODES.md). Features you do not use can be
switched off in `.env` (`JARVIS_FEATURE_DESKTOP=false`, `..._BROWSER`, `..._WEB`, `..._SCREEN`, `..._VOICE`) - their
tools disappear and their libraries are never loaded. See [PERFORMANCE.md](PERFORMANCE.md).
If something goes wrong: **diagnose.ps1** (or the setup page) creates `data\diagnostics-*.zip` - no keys, names,
paths or document contents - that you can send for help.

## 9. Voice, screen and the desktop (0.6)
- **🎧 Hands-free**: press it and talk; JARVIS answers and listens again. Settings -> Voice decides whether it
  listens right away, waits for "Hey JARVIS" (Hybrid/Power) or for an activation phrase ("يا جارفس", "Hallo
  JARVIS"). Talk over an answer to stop it. Setup and limits: [VOICE_SETUP.md](VOICE_SETUP.md).
- **🔈 Mute** closes the microphone everywhere (also Ctrl+Alt+M and the tray). A red indicator is shown whenever
  the microphone is open.
- **Computer -> screen**: choose a monitor, all screens or the active window; JARVIS lists errors and dialogs it
  sees, compares two screenshots, and can **watch the screen** for you (until something changes, an error appears
  or a text shows - at most 30 minutes, nothing saved). Apps you list there (and password managers always) are never
  captured; regions you add are always blacked out.
- **Quick window** (Ctrl+Alt+J or the tray): mode, STOP, mute and one command in a small window.
- **STOP**: the red button, Ctrl+Alt+End, the tray menu or the STOP strip in every dialog.

## 10. Privacy at a glance
Your files, index, screenshots, task checkpoints and reports stay in the JARVIS folder (`data\`). Cloud models see
only what you allowed (folder flag, approved screenshots, shared memories); credentials in tool results are removed
before anything leaves. In Private mode nothing is sent at all. Hands-free voice never uses cloud speech
recognition. See [SECURITY.md](SECURITY.md) for details and the remaining limits.


## 0.7.0: connected services, extensions, workflows

**Connected services.** Open **Integrations**, switch a service on and follow its card (details per service:
[INTEGRATIONS.md](INTEGRATIONS.md)). Then ask, for example: *"Show my unread mails from today"*, *"What is in my
calendar tomorrow?"*, *"List the open issues of octo/hello"*, *"Draft a reply to the last mail from Prof. Lauterbach"*.
Reading asks first (you can allow it in Permissions); sending, creating and deleting always show exactly what will
be sent and wait for you. Not yet tested with real accounts - please report what happens.

**Extensions.** **Extensions -> Add MCP server** or **Plugins -> Look for plugins**. Nothing runs until you switch it
on and approve its tools one by one. Each use asks by default. In Private mode they stop. They are programs written
by others and run with your rights: install only what you trust ([EXTENSIONS.md](EXTENSIONS.md)).

**Workflows.** **Workflows -> New workflow**: edit the example (tasks, order, trigger, budget) and save; or ask JARVIS
to propose one ("every weekday at 8 summarise my unread mails") - it is saved only after you approve the definition.
Runs appear with their progress; steps that change something or use data from mails, pages or webhooks wait for your
approval in the same dialog ([WORKFLOWS.md](WORKFLOWS.md)).

**Desktop and documents.** *"Close Notepad"* (JARVIS never discards unsaved work: it tells you about the save
question), *"Open Notepad, type ... and save it"* (one approval for all steps; STOP ends it), *"In plan.md replace
Monday with Tuesday"* (you see the change as a diff first; the original is kept and can be restored).
