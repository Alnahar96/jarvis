# ADR 0014 — Code execution sandbox and its limits

Status: accepted (2026-12-10)

## Decision
No shell and no model-generated commands. Four fixed templates (`pytest`, `unittest`, `compileall`, `npm test`)
with validated arguments run after a CODE_EXECUTION approval in a disposable copy under `data/sandbox`
(secrets, `.git`, virtualenvs and protected files not copied), with a scrubbed environment, CPU time, memory, file size
(Linux rlimits) or memory and process count (Windows Job Object), output and wall-clock limits, and process-tree kill on timeout/STOP.
Network: Linux uses an unprivileged network namespace (`unshare -rn`); where that is unavailable (Windows), a
`sitecustomize` socket guard blocks network for Python only and the run is labelled accordingly.
`JARVIS_CODE_REQUIRE_NETWORK_ISOLATION=true` refuses runs without OS-level isolation; `JARVIS_CODE_EXECUTION=off`
disables execution entirely.

## Consequences
+ Proportionate for running the owner's own tests on a low-end laptop without Docker.
− Not a security boundary against deliberately malicious code (especially on Windows). Documented in
  THREAT_MODEL.md and shown in every run report.
