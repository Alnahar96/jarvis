# Threat model — release 0.2 (real providers, voice, memory, agents)

No claim of production-grade security is made. This has not been independently reviewed.

## Assets
Tasks, notes, memories (incl. sensitive ones), conversation history (`data/jarvis.db`); the per-launch
session and CSRF tokens; provider API keys (`.env`); the owner's voice (transient, never stored);
provider budgets/money.

## Trust boundaries
1. **Browser ↔ backend** over HTTP on `127.0.0.1` only.
2. **Backend ↔ model provider**: the provider only *proposes* structured tool calls. Gemini/OpenAI are
   reached over HTTPS only when configured; prompts, authorized memories and tool results leave the machine.
4. **Browser ↔ speech services**: browser cloud recognition (Google/Microsoft) or Gemini STT receive audio
   only after an explicit disclosure / opt-in; on-device and local Whisper keep audio local.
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

## Additional threats in 0.2

| Threat | Control | Evidence |
|---|---|---|
| Unexpected provider charges | paid usage off by default; billable providers gated; daily request/token/cost limits; no automatic failover; ≤12 model calls per turn | `test_providers_real.py` (budget/cost/failover), `test_agents.py::test_turn_call_budget` |
| API key leakage | keys from env only, SecretStr, registered for log redaction, sent in headers not URLs | `test_api_keys_never_appear_in_logs_or_errors`, `test_api_keys_are_never_rendered` |
| Model-proposed harmful/unauthorized actions | validation (`extra="forbid"`, strict types), permission matrix, guards, per-agent allow-lists, approvals | `test_agents.py`, `test_providers_real.py` |
| Prompt injection via user text or stored memories | policy cannot be changed by model text; memories wrapped as untrusted data; injection-like memories excluded; untrusted context escalates intent tools to confirmation | `test_injected_instructions_cannot_bypass_policy`, `test_injected_memories_are_excluded_from_prompts`, `test_untrusted_context_escalates...` |
| Private memories sent to the cloud | per-record `allow_external` (default off), sensitive never by default, also enforced inside memory tools | `test_private_memories_are_not_sent_to_cloud_without_authorization`, `test_external_tools_only_see_authorized_memories` |
| Silent profiling / sensitive data storage | models may save memories only on explicit request; sensitive content needs consent; secrets refused | `test_model_cannot_silently_profile_the_user`, `test_sensitive_*`, `test_secrets_are_never_stored` |
| Audio exfiltration / always-on microphone | push-to-talk only, no continuous mode exists, disclosure before cloud STT, Gemini STT needs env opt-in, raw audio not stored | `test_voice.py` (consent, no transport call), UI test |
| Oversized/malformed audio uploads | WAV only, ≤4 MB, ≤60 s, Content-Length required, CSRF | `test_voice.py` validation tests |
| Fabricated capabilities | agents without real model or capability return honest limitations; research has no web tools | `test_fake_mode_agents_report_limitations_honestly`, `test_research_agent_cannot_fetch_urls` |
| Runaway agents | no recursion, sequential delegation (≤3), per-agent timeout and invocation limit, per-turn call budget | `test_agents.py` limit tests |

## Known limitations (accepted for 0.2)
- Provider behaviour is verified with mocks only (no live API access during development).
- Free-tier Gemini data may be used by Google to improve products (disclosed in the UI and docs).
- **Same-user local processes are trusted.** Any program running under the owner's Windows account can
  load `http://127.0.0.1:8000/` to obtain a session, or read `data/jarvis.db` directly. Malware on the
  laptop is out of scope for this release.
- The cookie has no `Secure` flag (plain HTTP on loopback). Acceptable only because traffic never leaves the machine.
- The database is not encrypted at rest. Use Windows account protection and BitLocker/device encryption.
- Rate limiter is in memory (resets on restart). Daily budget is a local estimate, not a provider bill.
- No retention/cleanup yet for audit rows, idempotency keys and expired approvals (planned with backup/export).
- Screen-reader testing has not been performed; only keyboard navigation and automated checks.
- Sensitive-data detection is heuristic.
- Tested on Linux (Python 3.12.3), **not yet on the owner's Windows laptop**.
