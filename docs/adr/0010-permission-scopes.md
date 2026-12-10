# ADR 0010 — Permission scopes and authorized folders enforced in code

Status: accepted (2026-12-10)

## Context
0.3 gives JARVIS access to files, the desktop, the screen, the web and code execution. Model instructions are not
a security control; a single per-tool permission level (0.2) cannot express "reading files is fine, deleting
asks, the desktop is off".

## Decision
- Eleven scopes (FILE_READ, FILE_WRITE, FILE_DELETE, APP_LAUNCH, DESKTOP_CONTROL, SCREEN_CAPTURE, BROWSER_READ,
  BROWSER_WRITE, CODE_EXECUTION, NETWORK_ACCESS, EXTERNAL_DATA_TRANSFER), each `off | ask | allow`, stored in
  SQLite and changed only by the owner through the CSRF-protected API.
- Every tool declares its scopes (`ToolSpec.scopes` or `scope_fn` for argument-dependent scopes, e.g. a capture
  with a cloud model adds EXTERNAL_DATA_TRANSFER). `policy.evaluate` turns `off` into DENY and `ask` into CONFIRM
  before the tool's own permission level is considered.
- FILE_DELETE, DESKTOP_CONTROL, BROWSER_WRITE, CODE_EXECUTION and EXTERNAL_DATA_TRANSFER can never be `allow`.
- File access additionally requires an explicitly authorized folder (read-only/read-write, cloud flag);
  the path guard resolves real paths and refuses anything outside, protected credential/system files and
  broad roots (drives, Windows, Program Files, the whole profile, AppData except Temp).

## Consequences
+ The model cannot widen its own access; tests assert decisions without any model.
+ The owner sees and changes permissions in one place (Permissions dialog).
− More approvals by default; "approve all for this task" mitigates this per run.
