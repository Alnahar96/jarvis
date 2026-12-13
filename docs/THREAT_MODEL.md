# Threat model — release 0.4 (resumable tasks, knowledge system, research, Windows setup)

No claim of production-grade security is made. This has not been independently reviewed.

## Assets
0.3 adds: the owner's files in authorized folders, the desktop session (keyboard/mouse/clipboard), screen
contents, JARVIS's browser profile, source code of analyzed projects.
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
5. **Backend ↔ file system** (0.3): only folders the owner authorized, through the path guard.
6. **Backend ↔ desktop** (0.3): OS input/UI Automation into allowlisted apps; screen pixels are untrusted input.
7. **Backend ↔ web** (0.3): public pages via the SSRF-safe fetcher or JARVIS's own browser profile.
8. **Backend ↔ child processes** (0.3): fixed command templates in a disposable copy with limits.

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

## Additional threats in 0.3

| Threat | Control | Evidence |
|---|---|---|
| Model reads files outside what the owner allowed | explicit folder authorization; realpath containment; `..`, absolute, UNC, device names, `~` refused; most specific folder decides | `test_path_guard_blocks_traversal_absolute_and_unknown_folders`, `test_read_only_folder_refuses_writes_and_nested_folder_decides` |
| Symlink / junction escape | resolved target must stay inside the folder; outside links hidden from listings | `test_symlink_leaving_the_folder_is_refused_and_hidden` |
| Credential theft from files | protected names (`.env`, keys, browser profiles, password DBs, hives) refused even inside authorized folders; broad system roots cannot be authorized | `test_protected_names_are_refused_even_inside_authorized_folders`, `test_broad_system_and_data_folders_cannot_be_authorized` |
| Destructive file operations | FILE_DELETE can never be "allow"; overwrite confirmation + backup; recycle bin; journal + undo; plan hash re-check | `test_overwrite_needs_confirmation_and_keeps_a_backup`, `test_organize_proposes_first_executes_only_after_approval_and_rejects_changed_plans` |
| Zip-slip / zip bombs | member paths validated, size/count/ratio limits, extraction only into authorized folders | `test_archives_are_created_and_extracted_safely` |
| Malformed/hostile documents | size limits, Pillow decompression-bomb guard, encrypted PDFs refused, per-format timeouts | `test_broken_encrypted_and_oversized_inputs_fail_cleanly` |
| Indirect prompt injection (documents, pages, screen, clipboard) | `<data>` wrapping, signal detection, neutralization; untrusted content escalates intent tools to approval; URL provenance check | `test_scenario_h_malicious_pdf_cannot_override_policy`, `test_injected_page_cannot_make_jarvis_exfiltrate_or_read_unauthorized_files`, `test_screen_text_with_injection_is_flagged_and_locate_finds_buttons` |
| Private documents/screens sent to the cloud | per-folder cloud flag (default off) → content withheld; screenshots only after EXTERNAL_DATA_TRANSFER approval, redacted; outbound secret redaction | `test_document_text_reaches_a_cloud_model_only_for_shared_folders`, `test_cloud_screenshot_analysis_needs_approval_and_sends_only_the_redacted_image`, scenario F |
| Runaway desktop automation | DESKTOP_CONTROL off by default; every input asks; app allowlist; protected processes; blocked key combos; per-run/per-task budgets; repetition detection; timeouts; STOP + fail-safe corner | `test_action_budget_repetition_and_timeouts_stop_runaway_automation`, `test_emergency_stop_releases_input_and_cancels_running_runs` |
| Automation bypassing OS security | no elevation, no login/UAC/credential windows, no `win+r`/`ctrl+alt+del` etc.; protected processes refused | `test_keyboard_input_only_into_allowlisted_non_protected_windows` |
| False success claims | tools verify (window appeared, file hash, rendered output); runs complete only on tool results | `test_app_failure_is_reported_not_claimed`, `test_task_specific_batch_approval_and_completion_only_after_tool_results` |
| SSRF / access to LAN or localhost via web tools | scheme/port/credential checks, DNS → public IPs only, pinned connection, redirects re-checked; browser routes intercepted | `test_private_and_loopback_addresses_are_blocked_for_real`, `test_redirects_are_followed_and_rechecked`, `test_real_browser_blocks_private_hosts_ai_sites_and_reports_captchas` |
| Automatic form submission / external communication | fill refuses password/card/OTP fields; submit buttons refused by click; submit needs BROWSER_WRITE approval | `test_real_browser_reads_fills_refuses_secrets_and_submits_only_after_approval` |
| CAPTCHA bypass / consumer-AI automation | challenge pages detected and reported as `captcha_detected` and never solved; chatgpt/gemini/claude web apps blocked | same browser tests |
| Model-generated shell commands | no shell; fixed argv templates with validated arguments; approval per run | `test_only_fixed_command_templates_with_validated_arguments` |
| Code execution damaging the host | disposable copy, scrubbed env, network namespace (Linux) / socket guard, CPU/memory/output/time limits, process-tree kill | `test_tests_run_in_an_isolated_copy_after_approval`, `test_sandbox_enforces_timeouts_output_and_memory_limits`, `test_sandbox_stop_kills_the_process_tree` |
| Malicious repository config (git hooks, fsmonitor) | git invoked with safe `-c` overrides, no hooks, read-only commands only | `test_git_inspection_is_read_only_and_ignores_repository_hooks` |
| Unapproved code changes / publishing | changes shown as diffs, applied only after approval with backup; no push/publish tool exists | `test_code_changes_are_proposed_as_diffs_and_applied_only_after_approval` |
| Unexpected costs from search/vision | default search Wikipedia (free); Brave classified billable; grounding counted against the budget; vision calls approved | `test_search_services_respect_the_zero_euro_budget` |

## Additional threats in 0.4

| Threat | Control | Evidence |
|---|---|---|
| Resumed task acts on stale or forged approval results | results stored with the approval in the DB; pending results replaced only from `pending_actions`; expired → `approval_expired`; session-bound resume | `test_expired_approval_is_reported_when_the_run_is_resumed`, `test_resume_is_refused_for_other_sessions_and_finished_runs` |
| Duplicate side effects after a crash or retry | "in flight" checkpoint → `interrupted_unknown_outcome`; identical mutating calls run once; idempotency keys include the cumulative round | `test_restart_recovery_resumes_an_interrupted_run_without_repeating_steps`, `test_identical_mutating_call_is_never_executed_twice` |
| Runaway agent loops / cost | repeated-failure refusal, failed-round stop, whole-run budgets (rounds, calls, tokens, time), per-request pause | `test_loop_protection_stops_a_model_repeating_the_same_call`, `test_whole_run_budget_stops_the_run_with_a_report` |
| Model ignores a rejection | rejected call marked as failed for loop protection; engine rule "never attempt a rejected action another way" | `test_rejection_is_reported_to_the_model_and_the_run_completes_without_the_action` |
| Artifact download used for XSS / exfiltration | only authorized folders, protected names refused, attachment + octet-stream + nosniff | `test_artifact_download_is_an_attachment_and_respects_folder_authorization` |
| Background watcher reads more than allowed | only folders marked watch + index_enabled; same path guard; local only; time-budgeted | `test_watched_folder_picks_up_new_changed_and_deleted_files` |
| Cross-language queries leak documents | only the query text is translated by the model; documents stay local; dense embeddings are local | `test_search_tool_passes_model_translations_as_variants` |
| Injected text in dialogs/menus | dialog text wrapped as untrusted; reading menus does not click; opening menus needs approval | `test_dialog_text_is_untrusted_and_protected_dialogs_are_flagged` |
| Owner wants a tool or site never used | per-tool rules (off/ask, tighten only), domain block/allow lists checked per redirect hop and in the browser | `test_per_tool_overrides_only_tighten`, `test_owner_domain_lists_restrict_every_web_path` |
| API key exposure during setup / support | hidden input, `.env` only, never printed; diagnostics "set/not set" + redaction | `test_wizard_writes_gemini_settings_without_echoing_the_key`, `test_diagnostics_never_contain_keys` |
| Stop script kills a foreign process | PID file + executable path + `-m app` command line verified before a tree kill | code review (PowerShell not executable in the build workspace) |
| Local model endpoint on another host | non-local `JARVIS_OLLAMA_URL` → provider counts as external (cloud rules) | `test_remote_ollama_counts_as_external` |

## Known limitations (accepted for 0.4)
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
- Tested on Linux (Python 3.12.3), **not yet on the owner's Windows laptop**; the PowerShell scripts were not executed. The Windows desktop backend,
  overlay, Windows OCR, Job Object limits and the Edge channel are implemented but untested.
- On Windows the code sandbox blocks network only for Python code (socket guard); it is not a security boundary
  against deliberately malicious code. Set `JARVIS_CODE_REQUIRE_NETWORK_ISOLATION=true` to refuse such runs.
- Same-user malware could drive the desktop or read authorized folders itself; out of scope.
- OCR-based screenshot redaction only removes text OCR recognized.
- With a system HTTPS proxy, DNS pinning is done by the proxy, not by JARVIS (rebinding protection weaker).

## 0.5 additions
| Threat | Mitigation | Evidence |
|---|---|---|
| A crash repeats a payment-like or destructive action | durable operation records, write-ahead effect log, reconciliation; uncertain actions need a fresh approval | `test_v5_e2e` crash tests (real SIGKILL / os._exit) |
| A cancelled operation keeps changing files | effect gate refuses effects after cancellation; source scan; child processes killed | `test_v5_cancellation` |
| Untrusted project code runs with the owner's rights | code execution off by default; trusted-only for folders the owner marks, labelled not isolated | `test_v3_web_dev` AUDIT-003 tests |
| A hostile document compromises the parser and then JARVIS | parsing in a separate killable process with a memory cap; JSON replies (no pickle), re-validated | `test_v5_cancellation::test_document_parsing_runs_in_the_isolated_process` |
| A hostile/broken model reply crashes JARVIS or triggers actions | defensive parsers, policy for every call, seeded random tests | `test_v5_model_failures` |
| A diagnostic report leaks private data | sanitizer for keys, names, paths, e-mail, IP, document names; counts only | `test_v5_diagnostics` |
| The model claims success it did not achieve | checked outcome from evidence; footer in the reply | `test_v5_outcomes` |


## Additional threats in 0.7.0
| Threat | Control | Test |
|---|---|---|
| Prompt injection in e-mails, issues, files, webhook bodies, MCP answers or tool descriptions makes JARVIS act | all such content is marked untrusted; afterwards every action asks; workflow tasks using it always wait for approval | `test_v7_integration_tools`, `test_v7_mcp`, `test_v7_security`, `test_v7_workflows` |
| A connector leaks its token to another host (redirect, crafted URL) | allowlist per connector, manual redirects, auth headers dropped across hosts, no credentials in URLs | `test_redirects_are_checked*`, `test_client_only_reaches_allowlisted_hosts*` |
| Duplicate e-mail/issue after a timeout | writes never retried; "outcome unknown" reported | `test_github_*`, `test_retries_only_safe_requests*` |
| OAuth login CSRF / code injection | PKCE, single-use 10-minute state | `test_oauth_*` |
| Webhook spoofing / flooding | token + optional HMAC, size and rate limits, loopback only | `test_inbound_webhooks*`, `test_inbound_webhook_endpoint*` |
| Malicious MCP tool changes its description after approval ("rug pull") | hash of name/description/schema; changed tools blocked until re-approved | `test_a_tool_that_changes_after_approval_is_blocked` |
| MCP server/plugin reads JARVIS secrets or calls the JARVIS API | minimal environment; API needs the owner's session + CSRF | `test_servers_get_a_minimal_environment*`, `test_extensions_cannot_use_the_jarvis_api*` |
| Plugin tampering, zip slip, symlinks | hashes checked at start; extraction refuses links and escapes | `test_a_modified_plugin*`, `test_plugin_archives*` |
| Private mode bypass by an extension | no start/stop on entering Private; only sandboxed (Linux) servers run | `test_private_mode_*` |
| Workflow loops (webhook -> workflow -> webhook) | one active run per workflow, runs per hour, workflows cannot start workflows, budgets | `test_one_active_run*`, `test_workflow_tools_refuse*` |
| Accepted risk | a malicious extension acts with the user's OS rights (not contained) | documented, dashboard warning |
