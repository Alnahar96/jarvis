# ADR 0017 — Windows setup scripts and optional local models

Status: accepted (2026-12-10)

## Decision
- PowerShell scripts in the project root (`install.ps1`, `start.ps1`, `stop.ps1`, `configure.ps1`,
  `diagnose.ps1`), compatible with Windows PowerShell 5.1, run per user with `-ExecutionPolicy Bypass` for that
  process only; no administrator rights, no machine-wide changes. Tesseract installation via winget is offered,
  never forced (its installer may ask Windows for permission).
- API keys are entered in the Python setup wizard with hidden input and written only to `.env` (backup `.env.bak`);
  they are never printed, logged or sent anywhere except to the provider itself.
- `start.ps1` runs JARVIS hidden with a PID file and logs; `stop.ps1` stops only a process that is this
  installation's Python running `-m app`, as a process tree (the venv launcher starts the real interpreter as a
  child). Hard stop is acceptable: SQLite is transactional and runs are checkpointed.
- Ollama is an optional local provider: free, nothing leaves the PC with a local URL; a non-local URL is treated as
  external (cloud rules apply).

## Consequences
− The scripts could not be executed in the Linux build workspace (no PowerShell; installing it was not permitted);
  they are statically reviewed only. `scripts/windows_acceptance.py` and docs/WINDOWS_SETUP.md give the owner exact
  verification steps.
