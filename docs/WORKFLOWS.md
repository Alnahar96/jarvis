# Workflows (0.7.0)

A workflow is a set of tasks with dependencies, run by hand, on a schedule or when something happens. JARVIS keeps
the queue in its database: runs continue after a restart.

## Definition
```json
{
  "name": "Morning summary",
  "trigger": {"type": "daily", "time": "08:00"},
  "tasks": [
    {"id": "mail", "kind": "integration", "service": "gmail", "action": "search",
     "params": {"query": "is:unread newer_than:1d"}},
    {"id": "cal", "kind": "integration", "service": "google_calendar", "action": "list_events",
     "params": {"time_min": "2026-12-14T00:00:00+01:00", "time_max": "2026-12-15T00:00:00+01:00"}},
    {"id": "summary", "kind": "agent", "after": ["mail", "cal"],
     "prompt": "Summarise: {{tasks.mail.output}} {{tasks.cal.output}}"}
  ],
  "budget": {"max_seconds": 900, "max_tokens": 20000, "max_cost_usd": 0, "max_task_runs": 50},
  "max_parallel": 2, "on_failure": "stop", "max_runs_per_hour": 12
}
```
- **Task kinds:** `tool` (any JARVIS tool with fixed `args`), `integration` (`service` + `action` + `params`),
  `agent` (a `prompt` for a normal JARVIS conversation run), `wait` (`seconds`), `approval` (`message` - waits for
  you).
- **Order:** `after` lists the tasks that must succeed first. Tasks without a common order may run in parallel, up
  to `max_parallel` **and** what the operating mode allows (twice its task limit, one under resource pressure).
  Up to 50 tasks; cycles and unknown dependencies are refused.
- **Passing data:** `{{tasks.<id>.output}}`, `{{tasks.<id>.output.<field>}}`, `{{trigger.body}}`,
  `{{trigger.files}}`. Only tasks that run before (directly or indirectly) may be referenced.
- **Triggers:** `manual`; `once` (`at`, local time); `interval` (`minutes`, at least 5); `daily` (`time` HH:MM,
  local time zone incl. daylight saving); `weekly` (`time` + `days`); `webhook` (`hook_id` of an incoming webhook);
  `folder` (`folder` = an authorized folder, `pattern` like `*.pdf`; new files start a run - checked every 30 s).

## Safety rules
- Every task goes through the central permission system exactly as a chat request would: scopes, per-tool rules
  (*ask*/*off*), STOP, Private mode, switched-off features.
- **Data from earlier tasks or from the trigger is untrusted** (e-mails, pages, webhook bodies, file lists): a task
  that uses it always waits for your approval, showing the exact arguments, even if the tool is normally allowed.
  An agent task with such data also runs with "untrusted input" (every action asks).
- **Retries** (`retries` 0-3) are used only for tasks that change nothing. A task that changes something is never
  repeated automatically.
- **After a restart** a task that was running is resumed if it changes nothing (or only JARVIS's own database,
  where an idempotency key makes a repeat return the stored result). A task that may already have changed something
  outside JARVIS waits for you: **Run again**, **Skip** or **Cancel**.
- **Approvals** expire after 24 hours (the task fails).
- **Loop protection:** one active run per workflow; at most `max_runs_per_hour` runs per workflow; workflows cannot
  create or start workflows; task-execution budget.
- **Budgets:** wall-clock time, model tokens and billed model cost (agent tasks; `max_cost_usd: 0` = no paid usage),
  number of task executions. Exceeding one cancels the run.
- **STOP** cancels all running workflow runs; **Cancel** stops one.
- An agent may propose a workflow (`create_workflow`); it is saved only after you approved the full definition.

## Where to see it
**Workflows** in the dashboard: saved workflows (on/off, run now, delete), recent runs with progress, each task's
status, the log, approval requests with their arguments, and the choices for interrupted tasks.

## Verification status
Engine, triggers, recovery and approvals: tested automatically (`tests/test_v7_workflows.py`, including one agent
task through the real orchestrator with the offline test model, and the dashboard in `scripts/ui_check.py`).
Long-running schedules over days and real connectors inside workflows: **not yet observed on a real installation**.
