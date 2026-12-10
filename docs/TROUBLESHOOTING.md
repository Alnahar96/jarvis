# Troubleshooting (0.3)

Windows-specific install problems: [WINDOWS.md](WINDOWS.md#troubleshooting). Start with
`.venv\Scripts\python scripts\check_env.py` — it reports Python, packages, Tesseract and languages, the browser,
pywinauto and sandbox isolation.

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
| `code_execution_unavailable` (reason: isolation) | `JARVIS_CODE_REQUIRE_NETWORK_ISOLATION=true` but no OS-level isolation | see WINDOWS.md (sandbox) |
| `code_execution_unavailable` (reason: disabled) | `JARVIS_CODE_EXECUTION=off` | set `approval` |
| `needs_real_provider` | free text for this agent needs Gemini/OpenAI | use the offline commands (`help`) or activate Gemini |
| Approval "expired" | approvals are valid for `JARVIS_APPROVAL_TTL_S` (5 min) | ask again |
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
