# Troubleshooting (0.6.1)

Windows install/start problems: [WINDOWS_SETUP.md](WINDOWS_SETUP.md#troubleshooting). Start with
`diagnose.ps1` (report without keys) or `.venv\Scripts\python scripts\check_env.py` — it reports Python, packages, Tesseract and languages, the browser,
pywinauto and sandbox isolation.

## First: the doctor (0.6.1)
```powershell
.\doctor.ps1                 # every check with OK / WARN / FAIL - works even if .venv is broken
.\doctor.ps1 -Repair         # the repair plan: every command, file edit (values hidden) and process - nothing changes
.\doctor.ps1 -Repair -Apply  # apply it, asking before each action (stopping a process always asks)
.\doctor.ps1 -Export         # data\jarvis-doctor-<time>.zip: sanitized report, crash reports, log tails, VS Code configs
```
It checks Python and `.venv`, packages against `constraints.txt`, `pip check`, native libraries ("DLL load failed" =
Visual C++ runtime missing), `.env` (names only), the folder (OneDrive, path length), write access, disk space, the
port and which program holds it, running JARVIS/worker processes, the database, CPU/RAM, graphics adapter and
driver, microphones and speakers, the Windows microphone privacy switch, execution policy, long paths, Controlled
Folder Access, Edge, Tesseract, Playwright, wake-word models, crash reports and logs.

Crash reports: every unhandled error writes `data\crash\crash-<time>-<id>.json` (secrets, names, paths, e-mail and
IP addresses removed; code locations as `app/x.py:123`). Hard crashes go to `data\crash\fault.log`. An error message
in the browser names the crash report.

## Where to look
| What | Where |
|---|---|
| Why an action was refused or asked | the reply text, the Timeline tab (plan + events), Permissions → Action history |
| Every tool call, approval, capture, transfer, stop | `GET /api/audit`, `GET /api/actions` (metadata only, secrets redacted) |
| Task state | Timeline tab; `GET /api/runs`, `GET /api/runs/{id}` |
| File changes and undo | Files → History (`GET /api/files/history`) |
| Pages JARVIS read | `GET /api/web/sources` (URL, time, hash) |
| Server log | the console window running `python -m app` |

## Common replies and what to do
| Reply / code | Meaning | Fix |
|---|---|---|
| `path_not_authorized` / `path_outside_authorized_folder` | path is outside every authorized folder | Files → Add folder; use the label path shown there |
| `protected_file` / `protected_folder` | credential/system file or folder (`.env`, keys, browser data, password DBs) | by design; JARVIS will not read it |
| `folder_read_only` | write into a read-only folder | Files → edit the folder → read-write, or choose another target |
| `content_withheld` | the folder is private, so its text was not sent to the cloud model | Files → folder → "cloud AI may read" (only if you accept that), or use fake/offline commands |
| `scope_off:<SCOPE>` | that scope is off | Permissions → set it to *ask* |
| `emergency_stop_active` | STOP latched | banner → **Re-arm** |
| `max_actions_per_run` / `action_budget_exhausted` | task hit its action limit | split the task; or raise `JARVIS_MAX_ACTIONS_PER_RUN` / `JARVIS_DESKTOP_MAX_ACTIONS_PER_TASK` |
| `repetition_detected` | the same desktop action repeated too often | check the screen; the model was looping |
| `not_verified` | an action ran but its effect could not be confirmed | check yourself; JARVIS does not report it as done |
| `tool_timeout` | a tool exceeded its time limit | large folder/PDF: index first; raise `JARVIS_INDEX_TIME_BUDGET_S` |
| `ocr_unavailable` | no OCR engine | install Tesseract (+ deu/ara) or set `JARVIS_OCR_ENGINE=off` |
| `image_too_large` / file listed but not parsed | input over the limits | `JARVIS_FILE_MAX_MB` (larger files are listed, not parsed); very large images are refused |
| `encrypted` | password-protected PDF/Office file | decrypt it yourself first |
| `search_unavailable` | search provider not configured or billable | `JARVIS_SEARCH_PROVIDER=wikipedia` (free) |
| `private_address_blocked` / `url_scheme_not_allowed` | URL points to localhost/LAN or uses a blocked scheme | by design; `JARVIS_WEB_ALLOW_PRIVATE_HOSTS=true` only for your own test servers |
| `unverified_url` (approval) | the model wants a URL that came from a document/page, not from you | approve only if you recognise it |
| `captcha_detected` / `captcha_detected_not_bypassed` | the site wants a human check | open it yourself; JARVIS does not solve CAPTCHAs |
| `consumer_ai_site_blocked` | consumer AI web apps are not automated | use the official API provider settings |
| `code_execution_unavailable` (reason: isolation) | `JARVIS_CODE_REQUIRE_NETWORK_ISOLATION=true` but no OS-level isolation | see WINDOWS_SETUP.md (sandbox) |
| `code_execution_unavailable` (reason: disabled) | `JARVIS_CODE_EXECUTION=off` | set `approval` |
| `needs_real_provider` | free text for this agent needs Gemini/OpenAI | use the offline commands (`help`) or activate Gemini |
| Approval "expired" | approvals are valid for `JARVIS_APPROVAL_TTL_S` (5 min) | press **Continue**: the task goes on and the model is told the action was not approved |
| Task **Paused** (step limit / time limit / model calls) | the request reached a per-request limit | **Continue** in the timeline; raise `JARVIS_MAX_TOOL_ROUNDS` / `JARVIS_REQUEST_DEADLINE_S` if it happens often |
| Task **Paused** (AI provider not responding) | provider failed twice | check the provider (Settings → Test), then **Continue** |
| Task **Paused** (interrupted by a restart) | JARVIS stopped while the task ran | check what was done (timeline), then **Continue**; calls that were running are reported as `interrupted_unknown_outcome` |
| `repeated_failed_call` / `repeated_call` | loop protection: the same call failed before / would repeat a change | the model must change its approach; do the step yourself if it is really needed twice |
| `repeated_failures` (task failed) | three steps in a row failed or were refused | read the timeline; fix the cause (permission, folder, file) and ask again |
| `run_limit_reached` | whole-task budget (rounds, model calls, tokens, time) | split the task, or raise `JARVIS_RUN_MAX_*` |
| `run_busy` (409) | the task is already running | wait; the timeline updates |
| `approval_pending` (409) on Continue | an approval of this task is still open | decide it first |
| `tool_off` / approval "You asked to confirm this tool every time" | your per-tool rule | Permissions → Per-tool rules |
| `domain_blocked_by_owner` / `domain_not_in_allowlist` | your `JARVIS_WEB_BLOCKED_DOMAINS` / `JARVIS_WEB_ALLOWED_DOMAINS` | adjust `.env`, restart |
| `no_menu_bar` / `menu_item_not_found` | the app has no UI Automation menu bar (e.g. ribbon apps) / the name differs | read the menu first (`read_menu`), use the exact item names |
| Cross-language search finds nothing offline | no model to translate and no multilingual model | use Gemini/Ollama, or install the multilingual model and verify it (EMBEDDINGS.md) |
| A task stays "stopping" | an action that cannot be interrupted is still finishing; it can no longer change anything | wait; `/api/workers` lists it; restarting JARVIS also ends it |
| Outcome "not verifiable" | the task changed something JARVIS cannot check (e.g. typed text) or had no checkable goal | look at the result yourself; next time name the file you want |
| An approval says "May already have happened before an interruption" | JARVIS crashed during that action and cannot check it | look first (e.g. the clipboard, the app); approve only if it did not happen |
| An approval says "Changes something an interrupted action may already have changed - check first" | an interrupted action touched the same file, folder or the desktop and its result is unknown | look at that file/folder first; approve only what is still needed. `diagnose.ps1` counts such unsettled actions |
| Outcome lists "check yourself: ..." | a requirement JARVIS cannot check (e.g. a scan without text, a path outside your folders) | check that point yourself |
| "code_execution_unavailable" / tests are not offered | code execution is off by default | only for your own code: `JARVIS_CODE_EXECUTION=trusted_only` + mark the folder "trusted code" |
| The setup page does not open | setup already finished | open http://127.0.0.1:8000/setup yourself |
| Ollama: `provider_unreachable` | Ollama not running / wrong URL | start Ollama; `JARVIS_OLLAMA_URL`; `ollama list` for the model name |
| `plan_changed_since_approval` / `file_changed_since_proposal` | files changed after the proposal | create a new proposal |

## Index and search
- Search finds nothing new: the index updates when you search or press **Index** on a folder; check
  `JARVIS_INDEX_MAX_FILES` and skipped folders (`node_modules`, `.git`, virtualenvs, caches).
- Arabic search: letter variants, diacritics and common prefixes/suffixes are normalized for matching; scanned
  Arabic needs Tesseract `ara`.
- Rebuild an index: remove and re-add the folder (your files are not touched).

## Browser
- Nothing opens: install Edge (Windows) or `playwright install chromium`; check `JARVIS_BROWSER_CHANNEL`.
- Wrong account / cookies: JARVIS's browser has its own profile (`data\browser-profile`); delete it to reset.
- A form was filled but not sent: by design — submitting needs your approval in the chat.

## Computer control
- Nothing happens on desktop commands: DESKTOP_CONTROL is off by default; the backend must be `windows`.
- An app is not in the list: Computer → Apps lets you allow known apps; the allowlist is enforced in code.
- Input into admin windows fails: Windows blocks it (UIPI); JARVIS does not elevate.
- Mouse stuck / runaway: press STOP (button, `Ctrl+Alt+S`, `Pause`, overlay) or move the mouse into the top-left
  corner; held keys are released.

## Reset
- Revoke everything: Permissions → all scopes off; Files → remove folders; Settings → provider `fake`.
- Start fresh: stop JARVIS, back up and delete `data\` (database, uploads, output, backups, screens, browser profile).
