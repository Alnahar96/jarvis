# Threat model — release 0.1 (local text MVP)

No claim of production-grade security is made. This has not been independently reviewed.

## Assets
Tasks, notes, conversation history (`data/jarvis.db`); the per-launch session and CSRF tokens;
future provider API keys (`.env`, not used in 0.1).

## Trust boundaries
1. **Browser ↔ backend** over HTTP on `127.0.0.1` only.
2. **Backend ↔ model provider**: the provider only *proposes* structured tool calls. In 0.1 the
   provider is the in-process fake; nothing leaves the machine.
3. **Backend ↔ SQLite file** on the local disk.

## Threats and controls

| Threat | Control in 0.1 | Evidence |
|---|---|---|
| Access from the LAN/internet | Settings refuse any host except 127.0.0.1; middleware rejects non-loopback peers | `test_only_loopback_bind_is_allowed`, `test_non_loopback_client_rejected` |
| DNS rebinding | Host header must be `127.0.0.1:<port>` or `localhost:<port>` | `test_unknown_host_header_rejected` |
| Cross-site request forgery from a malicious web page | SameSite=Strict HttpOnly cookie + X-CSRF-Token on mutations + required, allow-listed Origin + Sec-Fetch-Site check; no CORS headers | `test_post_without_csrf_rejected`, `test_foreign_origin_rejected`, `test_cross_site_fetch_metadata_rejected` |
| Token theft via URL/logs | Tokens only in cookie / page meta; log redaction of registered secrets and key patterns | `test_index_sets_strict_httponly_cookie_and_hides_session_token`, `test_session_and_csrf_tokens_never_logged` |
| XSS in the UI | DOM built with `textContent`; strict CSP (`script-src 'self'`, no inline/eval) | `app/static/app.js`, `test_security_headers` |
| Model proposes dangerous action | Static permission matrix; unknown/denylisted tools denied; Pydantic args with `extra="forbid"`, strict IDs, length limits | `test_policy.py`, `test_unknown_tool_proposal_is_denied_and_audited` |
| Destructive action without consent | delete note / clear history need a one-time, expiring, session-bound approval with hashed immutable args | `test_api_chat.py` approval tests |
| Approval replay / tampering / cross-session use | status check + atomic one-time update, args hash, session comparison, expiry, body `extra="forbid"` | `test_approve_deletes_exactly_once`, `test_tampered_stored_arguments_detected`, `test_foreign_session_cannot_use_approval`, `test_expired_approval_rejected`, `test_client_cannot_alter_approved_arguments` |
| Runaway agent loop / cost | ≤4 tool rounds, ≤4 calls per round, ≤30 s provider timeout, request deadline, rate limit, daily budget for external providers | `test_orchestrator.py` |
| Duplicate side effects on retry | Idempotency keys (chat + per tool call) stored in the same transaction as the change; mutations never retried | `test_duplicate_request_does_not_duplicate_tasks`, `test_mutations_are_never_retried` |
| Information leak in errors | Generic error codes/messages, no stack traces, validation errors don't echo input | `test_internal_errors_never_leak_stack_traces`, `test_validation_errors_do_not_echo_input` |
| Audit log leaking content | Audit stores metadata only; model-supplied names sanitized | `test_full_offline_demo_with_restart`, `test_unsafe_names_are_not_stored_verbatim` |
| Prompt injection via retrieved content | Not applicable yet (no retrieval). Policy already escalates intent-gated tools to CONFIRM when `untrusted_content_in_context` | `test_untrusted_context_escalates_intent_tools_to_confirmation` |

## Known limitations (accepted for 0.1)
- **Same-user local processes are trusted.** Any program running under the owner's Windows account can
  load `http://127.0.0.1:8000/` to obtain a session, or read `data/jarvis.db` directly. Malware on the
  laptop is out of scope for this release.
- The cookie has no `Secure` flag (plain HTTP on loopback). Acceptable only because traffic never leaves the machine.
- The database is not encrypted at rest. Use Windows account protection and BitLocker/device encryption.
- Rate limiter is in memory (resets on restart). Daily budget is a local estimate, not a provider bill.
- No retention/cleanup yet for audit rows, idempotency keys and expired approvals (planned with backup/export).
- Screen-reader testing has not been performed; only keyboard navigation and automated checks.
- Tested on Linux (Python 3.12.3), **not yet on the owner's Windows laptop**.
