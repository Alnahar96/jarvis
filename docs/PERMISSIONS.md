# Permissions: scopes, per-tool rules, agents and tools (0.7.0)

Every tool call passes the same server-side checks, in this order (`app/policy.py`):

1. **Known tool** (registry) and not on the permanent deny-list (`shell`, `read_file`, `fetch_url`, `send_email`, ...).
2. **Arguments** validated by a strict Pydantic model (`extra="forbid"`, lengths, patterns, enums).
3. **Agent allow-list** - an agent can only use the tools listed for it (it can never call another agent).
4. **Emergency stop** - tools marked *STOP-gated* are refused while STOP is latched.
5. **Scopes** - the owner's mode per capability: `off` denies, `ask` requires approval, `allow` passes. **Per-tool rules** (0.4) can additionally switch a single tool off or make it always ask.
   Argument-dependent scopes are added in code (e.g. `EXTERNAL_DATA_TRANSFER` when screen text would go to a cloud model).
6. **Guards** - argument checks that can only tighten (overwrite → confirm; URL not from you/search/page links → confirm).
7. **Permission level** - `ALLOW`; `INTENT` (allowed for your direct request, but escalated to approval as soon as
   untrusted content - documents, web pages, screen text, tool output - is in the turn); `CONFIRM` (always approval).
8. **Inside the tool** - path guard, folder access level, protected files, allowlists, limits, verification.

Approvals are one-time, expire after `JARVIS_APPROVAL_TTL_S` (300 s), are bound to the session and to a hash of the
exact arguments, and carry a **preview** where it matters (file operation list, code diff, sandbox command). Plans that
changed between approval and execution are refused (`plan_changed_since_approval`). The UI can approve all pending
actions **of one task** at once (each still bound to its own arguments).

## Scopes (owner settings: dashboard → Permissions)

| Scope | Default | Allowed modes | Covers |
|---|---|---|---|
| FILE_READ | allow | off/ask/allow | read, search, index inside authorized folders |
| FILE_WRITE | ask | off/ask/allow | create, copy, move, rename, generate (overwrites always ask) |
| FILE_DELETE | ask | off/ask | recycle bin (always asks) |
| APP_LAUNCH | ask | off/ask/allow | start allowlisted apps, open authorized files |
| DESKTOP_CONTROL | **off** | off/ask | windows, UI controls, keyboard, mouse |
| SCREEN_CAPTURE | ask | off/ask/allow | screenshots (never continuous) |
| BROWSER_READ | allow | off/ask/allow | open/read pages in JARVIS's own browser profile |
| BROWSER_WRITE | ask | off/ask | type/click in pages; submit always asks |
| CODE_EXECUTION | ask | off/ask | test commands - 0.5: additionally **off globally by default** (`JARVIS_CODE_EXECUTION=off`); with `trusted_only` only for folders marked *trusted code*; not isolated |
| NETWORK_ACCESS | allow | off/ask/allow | search service, public pages, downloads |
| EXTERNAL_DATA_TRANSFER | ask | off/ask | screenshots/clipboard/screen text to a cloud model |
| INTEGRATION_READ (0.7) | ask | off/ask/allow | read from connected services the owner switched on |
| INTEGRATION_WRITE (0.7) | ask | off/ask | send/create/change/delete in connected services - always with a preview |
| EXTERNAL_TOOLS (0.7) | ask | off/ask/allow | tools of approved MCP servers and plugins (each call also asks unless the owner exempted that tool) |

Document text reaches a cloud model only for folders you marked **"cloud AI may read"** (per folder, default off);
otherwise tools return metadata with `content_withheld`. Credentials found in any tool output are redacted before a
cloud call (`app/untrusted.py: redact_secrets`).

## Per-tool rules (0.4)
Besides the 11 scopes, the owner can make single tools stricter in Permissions → *Per-tool rules*:
**always ask** (every call needs approval) or **off** (always refused, reason `tool_off`). There is no setting that
loosens a rule: a tool's own level (e.g. CONFIRM for deletions) and the scope modes always still apply.
Policy order: deny-list → argument validation → agent allow-list → DENY level → STOP latch → scope off → **tool off**
→ guards → scope ask → **tool ask** → permission level (+ untrusted-content escalation).

## Agents

| Agent | Responsibility | Timeout | Free text needs a real model |
|---|---|---|---|
| orchestrator | routing (rules, or one structured model call), memory retrieval, plan, sequential delegation (≤ 3), combine | 10 s | – |
| personal_assistant | time, tasks/reminders, notes, conversation | 45 s | no |
| memory | memories and notes (consent rules) | 30 s | no |
| research | web search, reading pages, cited reports | 240 s | yes |
| study | university material: find, summarize with pages, quizzes, plans | 180 s | yes |
| developer | repositories, git (read-only), issues, diffs, tests (only when code execution is enabled) | 300 s | yes |
| file_intelligence | index, search, read, compare, organize, archives, generation | 300 s | yes |
| computer_control | apps, windows, UI Automation, volume, clipboard | 180 s | yes |
| vision | screenshots, OCR, UI elements, error explanation, cloud vision on approval | 120 s | yes |
| browser | supervised website interaction | 180 s | yes |
| system | CPU, memory, disk, battery, unresponsive apps | 30 s | yes |

"Free text needs a real model": with the offline fake provider only the documented grammar commands work
(`docs/COMMAND_GRAMMAR.md`); other requests to these agents get an honest "needs a real AI provider" reply.
Limits per user turn: ≤ 12 model calls (`JARVIS_AGENTS_MAX_PROVIDER_CALLS`), ≤ 6 tool rounds per agent
(`JARVIS_MAX_TOOL_ROUNDS` per request segment, default 10, hard cap 25; whole run: `JARVIS_RUN_MAX_ROUNDS` 40), ≤ 4 calls per round, ≤ 25 tool calls per task (`JARVIS_MAX_ACTIONS_PER_RUN`).
Desktop automation additionally: ≤ 25 actions per task, per-action timeout, repetition detection.

## Tool matrix (generated from the code)

INTENT = allowed for your direct request, approval once untrusted content is in the turn. PA = personal assistant,
Mem = memory, Res = research, Dev = developer, File = file intelligence, Comp = computer control, Vis = vision,
Brw = browser, Sys = system.

| Tool | Permission | Scopes | Changes state | PA | Mem | Res | Study | Dev | File | Comp | Vis | Brw | Sys |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| `analyze_errors` | ALLOW | FILE_READ | – |  |  |  |  | ✓ |  |  | ✓ |  |  |
| `analyze_project` | ALLOW | FILE_READ | – |  |  |  |  | ✓ |  | ✓ |  |  |  |
| `analyze_screenshot` | CONFIRM | EXTERNAL_DATA_TRANSFER | – |  |  |  |  |  |  |  | ✓ |  |  |
| `apply_code_change` | CONFIRM | FILE_WRITE | yes |  |  |  |  | ✓ |  |  |  |  |  |
| `ask_documents` | ALLOW | FILE_READ | – |  |  |  | ✓ |  | ✓ |  |  |  |  |
| `browser_click` | INTENT · STOP-gated | BROWSER_WRITE | yes |  |  |  |  |  |  |  |  | ✓ |  |
| `browser_fill` | INTENT · STOP-gated | BROWSER_WRITE | yes |  |  |  |  |  |  |  |  | ✓ |  |
| `browser_open` | ALLOW · STOP-gated | BROWSER_READ, NETWORK_ACCESS | – |  |  |  |  |  |  |  |  | ✓ |  |
| `browser_read` | ALLOW · STOP-gated | BROWSER_READ | – |  |  |  |  |  |  |  |  | ✓ |  |
| `browser_submit` | CONFIRM · STOP-gated | BROWSER_WRITE | yes |  |  |  |  |  |  |  |  | ✓ |  |
| `capture_screen` | ALLOW · STOP-gated | SCREEN_CAPTURE (+EXTERNAL_DATA_TRANSFER with a cloud model) | – |  |  |  |  |  |  |  | ✓ |  |  |
| `clear_history` | CONFIRM | – | yes | ✓ |  |  |  |  |  |  |  |  |  |
| `compare_documents` | ALLOW | FILE_READ | – |  |  |  | ✓ |  | ✓ |  |  |  |  |
| `compare_screenshots` | ALLOW | – | – |  |  |  |  |  |  |  | ✓ |  |  |
| `compare_versions` | ALLOW | FILE_READ | – |  |  |  |  | ✓ |  |  |  |  |  |
| `complete_task` | INTENT | – | yes | ✓ |  |  | ✓ |  |  |  |  |  |  |
| `copy_file` | INTENT | FILE_WRITE | yes |  |  |  |  |  | ✓ |  |  |  |  |
| `copy_to_clipboard` | INTENT | – | yes |  |  |  |  |  |  | ✓ |  |  |  |
| `create_folder` | INTENT | FILE_WRITE | yes |  |  |  |  |  | ✓ |  |  |  |  |
| `create_project_report` | INTENT | FILE_READ, FILE_WRITE | yes |  |  |  |  | ✓ |  |  |  |  |  |
| `create_report` | INTENT | FILE_READ, FILE_WRITE | yes |  |  |  | ✓ |  | ✓ |  |  |  |  |
| `create_research_report` | INTENT | FILE_WRITE | yes |  |  | ✓ |  |  |  |  |  |  |  |
| `create_task` | INTENT | – | yes | ✓ |  |  | ✓ |  |  |  |  |  |  |
| `create_zip` | INTENT | FILE_WRITE | yes |  |  |  |  |  | ✓ |  |  |  |  |
| `delete_note` | CONFIRM | – | yes | ✓ | ✓ |  |  |  |  |  |  |  |  |
| `documentation_gaps` | ALLOW | FILE_READ | – |  |  |  |  | ✓ |  |  |  |  |  |
| `download_file` | INTENT | FILE_WRITE, NETWORK_ACCESS | yes |  |  | ✓ |  |  | ✓ |  |  | ✓ |  |
| `explain_code` | ALLOW | FILE_READ | – |  |  |  |  | ✓ |  |  |  |  |  |
| `extract_archive` | INTENT | FILE_WRITE | yes |  |  |  |  |  | ✓ |  |  |  |  |
| `extract_info` | ALLOW | FILE_READ | – |  |  |  | ✓ |  | ✓ |  |  |  |  |
| `extract_tables` | ALLOW | FILE_READ | – |  |  |  | ✓ |  | ✓ |  |  |  |  |
| `fetch_page` | ALLOW | BROWSER_READ, NETWORK_ACCESS | – |  |  | ✓ |  |  |  |  |  | ✓ |  |
| `file_info` | ALLOW | FILE_READ | – |  |  |  |  |  | ✓ |  |  |  |  |
| `find_code_issues` | ALLOW | FILE_READ | – |  |  |  |  | ✓ |  |  |  |  |  |
| `find_duplicates` | ALLOW | FILE_READ | – |  |  |  |  |  | ✓ |  |  |  |  |
| `focus_window` | CONFIRM · STOP-gated | DESKTOP_CONTROL | yes |  |  |  |  |  |  | ✓ |  |  |  |
| `forget_memory` | CONFIRM | – | yes |  | ✓ |  |  |  |  |  |  |  |  |
| `generate_document` | INTENT | FILE_WRITE | yes |  |  | ✓ | ✓ |  | ✓ |  |  |  |  |
| `get_time` | ALLOW | – | – | ✓ |  |  | ✓ |  |  |  |  |  | ✓ |
| `git_diff` | ALLOW | FILE_READ | – |  |  |  |  | ✓ |  |  |  |  |  |
| `git_log` | ALLOW | FILE_READ | – |  |  |  |  | ✓ |  |  |  |  |  |
| `git_status` | ALLOW | FILE_READ | – |  |  |  |  | ✓ |  |  |  |  |  |
| `index_folder` | ALLOW | FILE_READ | – |  |  |  |  |  | ✓ |  |  |  |  |
| `inspect_archive` | ALLOW | FILE_READ | – |  |  |  |  |  | ✓ |  |  |  |  |
| `install_dependencies` | CONFIRM · STOP-gated | CODE_EXECUTION, NETWORK_ACCESS | yes |  |  |  |  | ✓ |  |  |  |  |  |
| `invoke_control` | CONFIRM · STOP-gated | DESKTOP_CONTROL | yes |  |  |  |  |  |  | ✓ |  |  |  |
| `launch_app` | INTENT · STOP-gated | APP_LAUNCH | yes |  |  |  |  |  |  | ✓ |  |  |  |
| `list_apps` | ALLOW | – | – |  |  |  |  |  |  | ✓ |  |  |  |
| `list_authorized_folders` | ALLOW | – | – |  |  | ✓ | ✓ | ✓ | ✓ | ✓ |  |  |  |
| `list_dialogs` | ALLOW | SCREEN_CAPTURE (+EXTERNAL_DATA_TRANSFER with a cloud model) | – |  |  |  |  |  |  | ✓ | ✓ |  |  |
| `list_folder` | ALLOW | FILE_READ | – |  |  |  |  | ✓ | ✓ | ✓ |  |  |  |
| `list_memories` | ALLOW | – | – |  | ✓ | ✓ |  | ✓ |  |  |  |  |  |
| `list_monitors` | ALLOW | – | – |  |  |  |  |  |  |  | ✓ |  |  |
| `list_notes` | ALLOW | – | – | ✓ | ✓ | ✓ |  |  |  |  |  |  |  |
| `list_tasks` | ALLOW | – | – | ✓ |  |  | ✓ |  |  |  |  |  |  |
| `list_windows` | ALLOW | – | – |  |  |  |  |  |  | ✓ | ✓ |  | ✓ |
| `locate_on_screen` | ALLOW | – | – |  |  |  |  |  |  |  | ✓ |  |  |
| `mouse_click` | CONFIRM · STOP-gated | DESKTOP_CONTROL | yes |  |  |  |  |  |  | ✓ |  |  |  |
| `move_file` | INTENT | FILE_WRITE | yes |  |  |  |  |  | ✓ |  |  |  |  |
| `open_menu` | CONFIRM · STOP-gated | DESKTOP_CONTROL | – |  |  |  |  |  |  | ✓ |  |  |  |
| `open_path` | INTENT · STOP-gated | APP_LAUNCH | yes |  |  |  |  |  | ✓ | ✓ |  |  |  |
| `organize_folder` | CONFIRM | FILE_WRITE (+argument-dependent) | yes |  |  |  |  |  | ✓ |  |  |  |  |
| `press_keys` | CONFIRM · STOP-gated | DESKTOP_CONTROL | yes |  |  |  |  |  |  | ✓ |  |  |  |
| `propose_code_change` | ALLOW | FILE_READ | – |  |  |  |  | ✓ |  |  |  |  |  |
| `propose_organization` | ALLOW | FILE_READ | – |  |  |  |  |  | ✓ |  |  |  |  |
| `read_clipboard` | CONFIRM | – (+argument-dependent) | – |  |  |  |  |  |  | ✓ |  |  |  |
| `read_document` | ALLOW | FILE_READ | – |  |  | ✓ | ✓ | ✓ | ✓ |  |  |  |  |
| `read_menu` | ALLOW | SCREEN_CAPTURE (+EXTERNAL_DATA_TRANSFER with a cloud model) | – |  |  |  |  |  |  | ✓ | ✓ |  |  |
| `rename_file` | INTENT | FILE_WRITE | yes |  |  |  |  |  | ✓ |  |  |  |  |
| `research_topic` | ALLOW | BROWSER_READ, NETWORK_ACCESS | – |  |  | ✓ |  |  |  |  |  |  |  |
| `reveal_in_explorer` | INTENT · STOP-gated | APP_LAUNCH | yes |  |  |  |  |  | ✓ | ✓ |  |  |  |
| `run_tests` | CONFIRM · STOP-gated | CODE_EXECUTION | – |  |  |  |  | ✓ |  |  |  |  |  |
| `running_apps` | ALLOW | – | – |  |  |  |  |  |  | ✓ |  |  | ✓ |
| `save_memory` | INTENT | – | yes | ✓ | ✓ |  | ✓ | ✓ |  |  |  |  |  |
| `save_note` | INTENT | – | yes | ✓ | ✓ |  |  |  |  |  |  |  |  |
| `search_files` | ALLOW | FILE_READ | – |  |  | ✓ | ✓ | ✓ | ✓ |  |  |  |  |
| `search_memory` | ALLOW | – | – | ✓ | ✓ | ✓ | ✓ | ✓ |  |  |  |  |  |
| `set_control_text` | CONFIRM · STOP-gated | DESKTOP_CONTROL | yes |  |  |  |  |  |  | ✓ |  |  |  |
| `set_volume` | INTENT · STOP-gated | – | yes |  |  |  |  |  |  | ✓ |  |  |  |
| `study_material` | ALLOW | FILE_READ | – |  |  |  | ✓ |  | ✓ |  |  |  |  |
| `summarize_document` | ALLOW | FILE_READ | – |  |  | ✓ | ✓ |  | ✓ |  |  |  |  |
| `system_status` | ALLOW | – | – |  |  |  |  |  |  |  |  |  | ✓ |
| `trash_files` | CONFIRM | FILE_DELETE | yes |  |  |  |  |  | ✓ |  |  |  |  |
| `type_text` | CONFIRM · STOP-gated | DESKTOP_CONTROL | yes |  |  |  |  |  |  | ✓ |  |  |  |
| `undo_file_batch` | CONFIRM | FILE_WRITE | yes |  |  |  |  |  | ✓ |  |  |  |  |
| `update_plan` | ALLOW | – | – | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| `web_search` | ALLOW | NETWORK_ACCESS | – |  |  | ✓ |  |  |  |  |  |  |  |
| `window_elements` | ALLOW | SCREEN_CAPTURE (+EXTERNAL_DATA_TRANSFER with a cloud model) | – |  |  |  |  |  |  | ✓ | ✓ |  |  |
| `window_state` | CONFIRM · STOP-gated | DESKTOP_CONTROL | yes |  |  |  |  |  |  | ✓ |  |  |  |
| `write_text_file` | INTENT | FILE_WRITE | yes |  |  |  |  |  | ✓ |  |  |  |  |
## 0.5 additions
- `run_tests` and `install_dependencies` are not offered to the model and are refused (`tool_disabled`) while
  `JARVIS_CODE_EXECUTION=off` (default). With `trusted_only` they additionally require the project folder's
  **trusted code** flag (Files dialog) and still ask every time.
- Tools of a switched-off feature (`JARVIS_FEATURE_*=false`) are hidden and refused the same way.
- Forced approvals: repeating a call whose outcome is uncertain after an interruption (and any desktop action after an
  uncertain desktop action) always asks, even if the tool normally runs directly; the card says "May already have
  happened before an interruption".
- A call the owner rejected is never proposed into execution again in the same run, also after a resume.


## 0.7.0 additions
- **Tools:** `list_integrations` (allow), `integration_read` (scope INTEGRATION_READ; guard: read actions only;
  Private mode refused before asking), `integration_write` (CONFIRM with the exact preview; scope INTEGRATION_WRITE),
  `list_external_tools` (allow; descriptions untrusted), `external_tool` (ALLOW_WITH_INTENT + scope EXTERNAL_TOOLS +
  guard: approved and unchanged tool, confirmation unless exempted, Private mode refused), `list_workflows`,
  `workflow_status` (allow), `create_workflow` (CONFIRM with the full definition), `start_workflow`
  (ALLOW_WITH_INTENT; refused inside workflows), `cancel_workflow_run`, `close_window` (CONFIRM, DESKTOP_CONTROL),
  `desktop_sequence` (CONFIRM; needs every scope of its steps; a step tool set to *off* blocks it),
  `edit_document` (CONFIRM with diff, FILE_WRITE).
- **Agents:** personal assistant: integrations (read/write), extensions, workflows; developer: integrations,
  extensions; research: integration reads; file intelligence: integration reads, `edit_document`; computer
  control: `close_window`, `desktop_sequence`.
- **Owner-only (dashboard/API, never an agent):** connecting services and saving secrets, creating webhook
  addresses, adding MCP servers, installing/activating plugins, approving MCP tools, app discovery and the app
  allowlist.
- **Workflows:** every task passes `policy.evaluate`; tasks that use data from earlier tasks or triggers always wait
  for approval.
