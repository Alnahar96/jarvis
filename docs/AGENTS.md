# Agents — responsibilities and permission matrix (0.4)

Source of truth: `app/agents/definitions.py` (also served at `GET /api/agents`).

## Rules that apply to every agent
- Agents only **propose** tool calls; the server policy decides. An agent's allow-list can only narrow
  the permission matrix, never widen it. Tools outside the allow-list are denied (`agent_not_permitted`).
- No agent can call another agent (no recursion). Delegation happens only in the orchestrator,
  **sequentially** (no parallel model requests), at most `JARVIS_AGENTS_MAX_DELEGATIONS` (default 3) subtasks.
- Each agent: ≤ 1 invocation per user turn, ≤ `JARVIS_MAX_TOOL_ROUNDS` (6) tool rounds, its own timeout, and a shared per-turn budget
  of `JARVIS_AGENTS_MAX_PROVIDER_CALLS` (default 12) model calls including routing.
- Destructive actions (delete note, forget memory, clear history) always create a pending approval.
- Every route and agent run is audited (`agent_route`, `agent_run`, plus `agent` on provider/tool events).
- Every tool call also passes the permission scopes, the path guard, the emergency STOP and the per-run action
  budget (`JARVIS_MAX_ACTIONS_PER_RUN`, 25) — see [PERMISSIONS.md](PERMISSIONS.md) for the full tool matrix.
- Missing capabilities are reported honestly. No agent has email, purchases, credential access, a shell,
  smart-home or remote access in this release.

## Matrix

| Agent | Responsibility | Allowed tools | Timeout | Free text needs real model |
|---|---|---|---|---|
| Orchestrator | intent, routing, memory retrieval, plan, delegation, combining, recording | `route_request` (structured routing output only) | 10 s | for `hybrid`/`llm` routing only |
| Personal Assistant | time, tasks, reminders, notes, conversation | get_time, create_task, list_tasks, complete_task, save_note, list_notes, delete_note*, clear_history*, search_memory, save_memory† | 45 s | no |
| Memory | search / save / forget memories and notes | search_memory, list_memories, save_memory†, forget_memory*, save_note, list_notes, delete_note* | 30 s | no |
| Research | web research with citations, reports, public downloads | web_search, fetch_page, research_topic, download_file, create_research_report, search_files, read_document, summarize_document, generate_document, list_authorized_folders, search_memory, list_memories, list_notes | 240 s | yes |
| Study | university material: overviews, summaries, deadlines, Q&A, study plans | study_material, search_files, read_document, summarize_document, ask_documents, extract_info, extract_tables, compare_documents, create_report, generate_document, list_authorized_folders, get_time, create_task, list_tasks, complete_task, search_memory, save_memory† | 180 s | yes |
| Developer | repositories, issues, logs, git (read-only), diffs, approved tests | analyze_project, find_code_issues, documentation_gaps, explain_code, analyze_errors, compare_versions, git_status, git_diff, git_log, propose_code_change, apply_code_change*, run_tests*, install_dependencies*, create_project_report, list_folder, read_document, search_files, list_authorized_folders, search_memory, save_memory†, list_memories | 300 s | yes |
| File Intelligence | search, read, analyze, organize and generate files | search_files, read_document, summarize_document, ask_documents, extract_info, extract_tables, compare_documents, study_material, file_info, list_folder, index_folder, find_duplicates, propose_organization, organize_folder*, copy_file, move_file, rename_file, create_folder, write_text_file, trash_files*, undo_file_batch*, create_zip, inspect_archive, extract_archive, generate_document, create_report, download_file, open_path, list_authorized_folders | 300 s | yes |
| Computer Control | apps, windows, UI Automation, keyboard/mouse, volume, clipboard | launch_app, open_path, list_apps, running_apps, list_windows, window_elements, focus_window, window_state, invoke_control, set_control_text, type_text, press_keys, mouse_click, set_volume, read_clipboard*, copy_to_clipboard, read_menu, open_menu*, list_dialogs, reveal_in_explorer, analyze_project, list_folder, list_authorized_folders | 180 s | yes |
| Vision | screenshots, OCR, error explanation, locating controls, comparing screenshots (0.6) | capture_screen, locate_on_screen, analyze_screenshot*, analyze_errors, list_windows, window_elements, read_menu, list_dialogs, list_monitors, compare_screenshots | 120 s | yes |
| Browser | controlled browser (own profile), reading, supervised forms | browser_open, browser_read, browser_fill, browser_click, browser_submit*, fetch_page, download_file | 180 s | yes |
| System | resources, processes, windows, time | system_status, running_apps, list_windows, get_time | 30 s | yes |

\* always requires confirmation (or is gated by an "ask" scope by default — see PERMISSIONS.md) ·
† requires consent unless the user explicitly asked to remember; sensitive content always requires consent;
secrets are refused. In offline (fake) mode the fixed commands of docs/COMMAND_GRAMMAR.md work for every agent.

All working agents also have `update_plan` (0.4): it records the task plan and its revisions in the timeline and
changes nothing else. Agents run inside the resumable execution engine (ADR 0015): a round with a pending approval
stops the agent; after the decision the same agent continues with the real result.

## Permission levels and scopes
Tool permission levels (ALLOW, ALLOW with direct user intent, CONFIRM, DENY) and the 11 scopes are listed per
tool in [PERMISSIONS.md](PERMISSIONS.md). Cloud models only see memories the owner authorized (`allow_external`)
and file content from folders marked "cloud AI may read".

## Routing
- `rules` (default): multilingual keyword scoring (EN/DE/AR, normalized). No extra model call.
  Fake provider: routed by the grammar's tool (e.g. `remember:` → Memory).
- `hybrid`: rules first; if confidence < `JARVIS_ROUTER_CONFIDENCE_THRESHOLD` one forced `route_request` call.
- `llm`: always one routing call; may split a message into up to 3 subtasks.
Invalid routing output falls back to the rules result (audited as `route_invalid`).

## Contracts
`AgentRequest` / `AgentResult` (Pydantic, `extra="forbid"`): agent, task, language, status
(`ok | partial | error | limited | skipped`), reply, error_code, duration_ms, provider_calls, actions.
