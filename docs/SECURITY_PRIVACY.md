# Security and privacy (0.3)

## Principles
1. **The server decides.** Models propose tool calls; `policy.evaluate` and the tools enforce scopes, approvals,
   allow-lists, the path guard and limits in code. Instructions in prompts are a second line, never the only one.
2. **Least privilege.** Nothing is readable until you authorize a folder; desktop control is off; deletion, cloud
   transfer of private content, code execution and form submission always ask.
3. **Data stays local by default.** Only content you authorized (per folder, per memory, per screenshot) reaches a
   cloud model, and every outbound tool result is scrubbed of credentials.
4. **Untrusted content is data.** Documents, web pages, screen text, clipboard, program output and UI element values
   are wrapped in `<data source=… warning=…>` blocks, scanned for instruction-like text, and — once present in a
   turn — escalate every intent-level action to an explicit approval.
5. **Verifiable results.** Tools return `verified`; runs complete only on tool results; the audit log, run timeline,
   file journal and web-source records (URL, retrieval time, SHA-256) make every action traceable.

## Controls by requirement
| Requirement | Implementation |
|---|---|
| Centralized authorization before every tool | `app/policy.py` (scopes, guards, permissions, STOP) + agent allow-lists |
| Least privilege / explicit consent | default scope modes; per-folder access & cloud flag; approvals with preview |
| Confirmation expiration | `JARVIS_APPROVAL_TTL_S` (300 s), one-time, session-bound, argument hash, plan hash |
| Task-specific authorization | approvals belong to a run; "approve all for this task" decides only that run's actions |
| Tool argument validation | Pydantic models with `extra="forbid"`, limits and patterns |
| Prompt-injection defences | data wrapping + neutralized delimiters, injection signals, untrusted-content escalation, URL provenance guard, protected files, path guard, consumer-AI sites blocked |
| Rate limits | API rate limiter, daily request/token/cost budgets, per-turn model-call budget, per-run action budget, desktop action budget |
| Audit trails | `audit_events` (tool calls, approvals, captures, transfers, stops), `run_events`, `file_operations`, `web_sources` |
| Emergency cancellation | STOP button/hotkey/overlay/fail-safe corner → cancel tokens, release input, close browser, kill sandbox, latch |
| Secret redaction | logs (`audit.install_log_redaction`), outbound tool results (`untrusted.redact_secrets`), screenshots (OCR redaction), code issue reports (values hidden) |
| No public exposure | host fixed to 127.0.0.1; Host/Origin/Sec-Fetch checks; no CORS; CSRF; HttpOnly SameSite=Strict cookie |

## Privacy notes
- **Gemini free tier**: Google states that free-tier prompts and responses may be used to improve its products. With
  `JARVIS_SEARCH_PROVIDER=gemini` your search queries go to Google as well. Use the paid tier (and set
  `JARVIS_GEMINI_TIER=paid`, `JARVIS_ALLOW_PAID_USAGE=true`) if that is not acceptable.
- **Screenshots** are stored redacted, for 24 h by default, only on your disk; cloud analysis sends a redacted and
  downscaled copy after your approval and is recorded as `external_transfer`.
- **Web pages** are fetched without cookies or JavaScript (fetcher) or in JARVIS's own browser profile (browser);
  your everyday browser profile, passwords and cookies are never touched.
- **Never accessed**: credential stores, browser password/cookie databases, SSH/cloud keys, password-manager files,
  registry hives, JARVIS's own `.env` and data directory (protected even inside authorized folders).

## Residual risks (accepted, documented)
- The sandbox is not a security boundary against malicious code; on Windows network blocking covers Python only.
- A model with an authorized, cloud-shared folder can read and summarize anything in that folder for the cloud.
- OCR-based redaction misses text OCR cannot read (tiny fonts, images of text in odd fonts).
- DNS rebinding is prevented by connection pinning only without a system proxy.
- UI Automation can type into an allowlisted app's embedded terminal (e.g. VS Code) — each keystroke action is
  approved individually and shows the exact text.
