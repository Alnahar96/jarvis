# ADR 0020 - No untrusted code execution without an OS sandbox (0.5)

## Status
Accepted (0.5.0). Supersedes the default of ADR 0014. Answers audit finding AUDIT-003.

## Context
The 0.3/0.4 "sandbox" (copy, scrubbed environment, resource limits, network namespace or a Python socket hook) runs
code as the owner's user. It is damage control, not a security boundary. A genuine boundary on Windows (AppContainer,
Windows Sandbox) or Linux (bubblewrap) is not integrated and could not be verified in the build environment.

## Decision
- `JARVIS_CODE_EXECUTION=off` by default; the tools are not offered and are refused.
- `trusted_only`: fixed templates for folders the owner marks "trusted code", every run approved, labelled "NOT
  isolated"; status reports `security_boundary: false`; the socket hook is not called a network block.
- Process trees die on timeout, cancel, STOP and when JARVIS dies (Linux PR_SET_PDEATHSIG, Windows Job Object +
  `taskkill /T`).

## Consequences
+ JARVIS never runs code it cannot contain without the owner explicitly vouching for that code.
- The developer workflow "run the tests" needs a one-time opt-in. A real sandbox (e.g. Windows Sandbox) is future work.
