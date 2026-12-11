# ADR 0018 - Execution lifecycle: operations, effect log, gated effects, confirmed cancellation (0.5)

## Status
Accepted (0.5.0). Answers audit findings AUDIT-002 and AUDIT-004.

## Context
0.4 waited for tool threads with `asyncio.wait_for(asyncio.to_thread(...))`: a timeout or cancel stopped the
waiting, not the work, and the run was reported cancelled while the thread could still change files. After a crash
the engine told the model "outcome unknown, check before repeating" - nothing enforced it.

## Decision
- Every call gets a durable `op_id` (checkpointed with the round) and an `operations` row before it runs.
- Every side effect on the owner's files, the desktop or the browser goes through `execution.perform()`: refuse
  after cancellation, write the intent (target, expected/previous SHA-256, temp file) to `effect_log`, perform one
  atomic step, mark it done. A test scans the source for file changes outside the gate.
- Startup reconciliation classifies interrupted operations as done / not_done / partial / unknown from the disk;
  database tools commit their success record with their change (no record = rolled back).
- Uncertain repeats require a fresh approval; verified-done mutating calls are not executed twice.
- Workers are tracked; cancellation is requested (revoke + token + kill child processes) and *confirmed* only when
  the thread ended and processes are reaped; runs show `stopping` meanwhile.
- Work that can block in third-party code runs in a killable child process (`app.isolated_worker`, JSON lines).

## Consequences
+ No silent duplicate side effects after a crash; cancellation is truthful; hanging parsers can be killed.
- Two extra SQLite commits per side effect (measured as negligible for typical batches; large batches cost seconds).
- Threads still cannot be killed; desktop/browser effects remain "unknown" after a crash (handled by approvals).
