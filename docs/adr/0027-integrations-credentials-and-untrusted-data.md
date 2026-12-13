# ADR 0027 - Connector secrets in the OS credential store; two generic integration tools (0.7.0)

## Status
Accepted (0.7.0).

## Context
Connectors need OAuth tokens, API keys, client secrets and secret URLs. The standing rules say secrets live only in
`.env` or the environment, never in logs, Git, reports or memory. OAuth tokens change at runtime, so `.env` does
not fit. Thirteen connectors with about 45 actions must follow one permission scheme.

## Decision
- Secrets are stored in the Windows Credential Manager (generic credentials `jarvis:<service>:<kind>`, split into
  parts above 2.5 KB), otherwise in the `keyring` library, otherwise in memory only (shown as such). No plain-file
  fallback. Every secret JARVIS handles is registered for redaction (logs, errors, crash reports, diagnostics).
- Each connector action has a kind (`read`, `write`, `send`, `delete`) and a typed parameter model; every non-read
  action has a preview. Two tools expose all of them: `integration_read` (scope INTEGRATION_READ, off/ask/allow)
  and `integration_write` (always CONFIRM with the preview; scope INTEGRATION_WRITE off/ask only).
- One HTTP client for all connectors: host allowlist, manual redirects, egress gate (`integrations`), retries only
  for requests that cannot change anything twice, size caps, structured errors.
- OAuth uses PKCE and single-use, ten-minute state; `/oauth/callback` is the only route exempt from the cross-site
  check, and it does nothing but finish a flow the owner started.

## Consequences
- Windows Credential Manager code is untested until MAN-31.
- Workflow and agent access to services goes through the same two tools, so the same approvals apply everywhere.
