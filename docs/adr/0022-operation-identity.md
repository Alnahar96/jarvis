# ADR 0022 - Operation identity for completion matching and crash-recovery binding (0.5.1)

## Status
Accepted (0.5.1). Refines ADR 0018 (execution lifecycle) and ADR 0019 (objective outcomes). Answers findings 1 and 3
of the independent review of 0.5.0.

## Context
0.5.0 decided "is this failure resolved?" and "is this uncertain operation settled?" by tool name, and "is the model
repeating an uncertain effect?" by the exact argument hash. Both are wrong in opposite directions: tool names are too
coarse (file B settled file A), argument hashes too fine (another spelling or another tool bypassed the protection).

## Decision
- A call's identity = tool + normalized arguments + the resources it is about + the resources it may change
  (`app/opident.py`). Paths are resolved through the PathGuard and case-folded where the file system is; folders
  overlap their contents; desktop/browser actions share a channel resource.
- Timeline events carry digests of the identity; the operation journal stores identity and resources (schema v7).
- Outcome: a failure is settled only by a later success of the same tool on the same resources (or, without
  resources, the same normalized arguments). Uncertain operations are settled only by reconciliation or by an
  owner-approved operation on the same resources completed after the uncertainty arose.
- Recovery: before any changing call, overlapping open uncertain operations of any run are reconciled again; what
  is still unknown forces a fresh approval that says why.
- Every changing file tool must declare which arguments it changes (`WRITES`); a test enforces it.

## Consequences
+ No false completion from unrelated successes; no duplicate side effect through another tool or spelling.
- More approval questions after interruptions (deliberately broad binding).
- Rows written by 0.5.0 have no stored identity: bound through their approval arguments or effect log.
