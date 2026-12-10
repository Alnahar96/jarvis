# Agents — responsibilities and permission matrix

Source of truth: `app/agents/definitions.py` (also served at `GET /api/agents`).

## Rules that apply to every agent
- Agents only **propose** tool calls; the server policy decides. An agent's allow-list can only narrow
  the permission matrix, never widen it. Tools outside the allow-list are denied (`agent_not_permitted`).
- No agent can call another agent (no recursion). Delegation happens only in the orchestrator,
  **sequentially** (no parallel model requests), at most `JARVIS_AGENTS_MAX_DELEGATIONS` (default 3) subtasks.
- Each agent: ≤ 1 invocation per user turn, ≤ 4 tool rounds, its own timeout, and a shared per-turn budget
  of `JARVIS_AGENTS_MAX_PROVIDER_CALLS` (default 12) model calls including routing.
- Destructive actions (delete note, forget memory, clear history) always create a pending approval.
- Every route and agent run is audited (`agent_route`, `agent_run`, plus `agent` on provider/tool events).
- Missing capabilities are reported honestly. No agent has web search, file access, code execution,
  browser automation, email or device control in this release.

## Matrix

| Agent | Responsibility | Allowed tools | Timeout | Needs real model |
|---|---|---|---|---|
| Orchestrator | intent, routing, memory retrieval, delegation, combining, recording | `route_request` (structured routing output only) | 10 s | for `hybrid`/`llm` routing only |
| Personal Assistant | time, tasks, reminders (tasks with due dates), notes, conversation | get_time, create_task, list_tasks, complete_task, save_note, list_notes, delete_note*, clear_history*, search_memory, save_memory† | 45 s | no (fake grammar works) |
| Memory | search / save / forget memories and notes | search_memory, list_memories, save_memory†, forget_memory*, save_note, list_notes, delete_note* | 30 s | no |
| Research | answers from memories/notes + clearly labelled general knowledge; **no web** | search_memory, list_memories, list_notes | 45 s | yes |
| Study | explanations, quizzes, study plans as tasks | get_time, create_task, list_tasks, complete_task, search_memory, save_memory† | 45 s | yes |
| Developer | explain/review pasted code; **no files, no execution** | search_memory, save_memory†, list_memories | 45 s | yes |

\* always requires confirmation · † requires consent unless the user explicitly asked to remember; sensitive content
always requires consent; secrets are refused.

## Permission matrix (tools)
| Level | Tools |
|---|---|
| ALLOW | get_time, list_tasks, list_notes, search_memory, list_memories |
| ALLOW with direct user intent (+ guards) | create_task (secrets refused), complete_task, save_note (sensitive → consent), save_memory (consent unless explicit request) |
| CONFIRM | delete_note, clear_history, forget_memory (+ any intent tool when untrusted content is in context) |
| DENY | everything else: shell, files, URLs, email, purchases, credentials, policy changes, unknown tools |

Cloud models only see memories the owner authorized (`allow_external`), never sensitive ones by default —
also inside `search_memory` / `list_memories` results.

## Routing
- `rules` (default): multilingual keyword scoring (EN/DE/AR, normalized). No extra model call.
  Fake provider: routed by the grammar's tool (e.g. `remember:` → Memory).
- `hybrid`: rules first; if confidence < `JARVIS_ROUTER_CONFIDENCE_THRESHOLD` one forced `route_request` call.
- `llm`: always one routing call; may split a message into up to 3 subtasks.
Invalid routing output falls back to the rules result (audited as `route_invalid`).

## Contracts
`AgentRequest` / `AgentResult` (Pydantic, `extra="forbid"`): agent, task, language, status
(`ok | partial | error | limited | skipped`), reply, error_code, duration_ms, provider_calls, actions.
