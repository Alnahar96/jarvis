# ADR 0019 - Objective-level outcomes separate from the lifecycle state (0.5)

## Status
Accepted (0.5.0). Answers audit finding AUDIT-001.

## Context
0.4 set `completed` when tools succeeded, which is not evidence that the owner's objective was achieved.

## Decision
- Keep `runs.state` (lifecycle, database compatible) and add `runs.outcome` + `outcome_json`: COMPLETED,
  PARTIALLY_COMPLETED, FAILED, BLOCKED, CANCELLED, UNKNOWN_OUTCOME.
- Decide the outcome only from evidence JARVIS checks: deliverables from the request and the plan (on disk, format,
  written by this run per the effect log), structured acceptance criteria, grammar commands, open plan steps,
  unresolved failures, rejections and expiries, uncertain effects.
- A run is `completed` only with COMPLETED; the outcome is appended to the reply and shown in the UI.
- `update_plan` gains `deliverables` and `acceptance`; the engine reminds the model once to close open plan steps.

## Consequences
+ The model's wording can never claim more than was verified.
- More runs end as "partially completed" or "not verifiable" with models that do not declare plans; the reminder
  and the request-deliverable detection reduce this. 7 test expectations changed (documented).
