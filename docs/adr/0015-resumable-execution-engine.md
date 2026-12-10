# ADR 0015 — Resumable execution engine

Status: accepted (2026-12-10)

## Context
Until 0.3 a chat turn was one bounded loop inside one HTTP request. An approval ended the model's work: the action
ran after the decision, but the model never saw the result, so multi-step tasks stopped at the first approval.
A restart lost every task in flight.

## Decision
- The loop state (routed subtasks, conversation rounds incl. provider metadata such as Gemini thought signatures,
  counters, loop-protection memory, engine notes) is checkpointed to `runs.engine_json` after every round and
  before executing a round's calls ("in flight").
- A round with a pending approval stops the run (`awaiting_approval`) without asking the model again. The decision
  stores the real result with the approval; once nothing is pending, the run continues with those results
  (approved → result, rejected → `rejected_by_owner`, expired → `approval_expired`).
- Pause points: owner pause, request deadline, step limit per request, request call budget, provider failure after
  one retry. A paused run continues with **Continue**. At startup, runs that were executing become
  `paused (interrupted)`; in-flight calls are reported as `interrupted_unknown_outcome`. Runs are never resumed
  automatically after a restart: the owner looks first.
- Loop protection: a call that failed is not executed again with the same arguments; identical mutating calls run
  once, identical read-only calls twice; consecutive failed rounds add an engine note (replan) and stop the run after
  three. Whole-run budgets: rounds, model calls, tokens, active time.
- `update_plan` records the model's plan and revisions (timeline + UI); the final report is built from the timeline
  and tool results only.
- With the offline grammar (fake provider) there is no model to continue; decisions settle the run as before.

## Consequences
+ Approvals no longer break tasks; long tasks survive deadlines and restarts; the owner keeps control at each step.
− More database writes per round (measured: median 45 ms per fake-mode request incl. HTTP).
− A run can only resume with the same provider family that produced its metadata (switching mid-task is unsupported).
