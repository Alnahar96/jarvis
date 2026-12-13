# Security and privacy (0.7.0)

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
| Deny by default | unknown tools, unauthorized folders, protected files, DESKTOP_CONTROL, non-allowlisted apps and (optionally) non-allowlisted domains are refused; nothing is readable before a folder is added |
| Per-folder and per-tool permissions (0.4) | folder access level + cloud flag + watch flag; per-tool rules *always ask* / *off* (tighten only) |
| Reversible operations | file journal + undo, backups before overwrites/code changes, recycle bin; approvals show previews |
| Network restrictions (0.4) | SSRF-safe fetcher (public IPs only), owner domain block/allow lists for fetcher and browser, consumer-AI sites blocked; local model servers reached without system proxies (0.5) |
| Resource and token budgets (0.4) | per request: rounds, model calls, deadline; per run: rounds, model calls, tokens, active time; daily cloud budgets |
| Confirmation expiration | `JARVIS_APPROVAL_TTL_S` (300 s), one-time, session-bound, argument hash, plan hash |
| Task-specific authorization | approvals belong to a run; "approve all for this task" decides only that run's actions |
| Tool argument validation | Pydantic models with `extra="forbid"`, limits and patterns |
| Prompt-injection defences | data wrapping + neutralized delimiters, injection signals, untrusted-content escalation, URL provenance guard, protected files, path guard, consumer-AI sites blocked |
| Rate limits | API rate limiter, daily request/token/cost budgets, per-turn model-call budget, per-run action budget, desktop action budget |
| Audit trails | `audit_events` (tool calls, approvals, captures, transfers, stops), `run_events`, `file_operations`, `web_sources` |
| Emergency cancellation | STOP button/hotkey/overlay/fail-safe corner → cancel tokens, side effects revoked (effect gate), child processes killed (tree), release input, close browser, latch; 0.5: STOP/cancel report *confirmed* only when every worker has really ended |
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

## 0.4 additions
- **Resumable runs**: checkpoints (`runs.engine_json`) stay in the local database. A resumed run gets the real outcome
  of every decision; rejected actions are reported as `rejected_by_owner` and are not retried unchanged; calls that
  were running during a crash are reported as `interrupted_unknown_outcome`. Runs never resume automatically after a
  restart.
- **Loop protection** refuses repeated failed calls and duplicate mutating calls; consecutive failures stop the run.
- **Setup**: API keys are typed hidden into the setup wizard, stored only in `.env` (with `.env.bak`), never printed;
  diagnostics report only "set / not set" and pass through secret redaction.
- **Downloads of artifacts** are served as `attachment` with `application/octet-stream` and `nosniff`, only from
  authorized folders, so nothing from a folder is rendered in JARVIS's origin.
- **Web**: Wikimedia asks API clients for a contact in the User-Agent; JARVIS sends one only if you set
  `JARVIS_WEB_CONTACT`. Public PDFs are read in memory with size limits.
- **Ollama**: local by default; a non-local `JARVIS_OLLAMA_URL` is treated as an external provider.

## 0.5 additions
| Topic | Implementation |
|---|---|
| Untrusted code execution | **Off by default** (`JARVIS_CODE_EXECUTION=off`): no OS sandbox is available, so JARVIS does not run untrusted code at all. `trusted_only` runs fixed test templates only for folders the owner marked "trusted code"; the approval says "NOT isolated"; the status reports `security_boundary: false`. Damage control only: temporary copy, no API keys/tokens in the environment, CPU/memory/file-size limits, process tree killed on timeout/cancel/STOP and when JARVIS dies. |
| Side effects after cancellation | every change of the owner's files, desktop input and browser interaction passes `execution.perform()`: refused once cancellation was requested, logged before and after. A test scans the source for file changes outside the gate. |
| Crash safety | durable operation records and a write-ahead effect log; reconciliation against the disk at startup; uncertain actions are never repeated without a fresh approval |
| Hostile documents | parsed in a separate killable process with a memory cap; replies are JSON (a compromised parser cannot execute code in JARVIS via pickle); extraction results are re-validated |
| Hostile model output | every provider reply passes a defensive parser; malformed shapes become `provider_malformed_response`; tested with seeded random replies (no unhandled error, no unapproved irreversible action, nothing outside authorized folders) |
| Diagnostics | the export contains no keys, user/computer names, home or folder paths, document names/contents, e-mail or IP addresses (sanitizer + planted-data test) |
| Setup page | the API key travels from the setup page to 127.0.0.1 only (session cookie + CSRF + Origin), is written to `.env` (backup kept), registered for log redaction and never returned |

## Residual risks (accepted, documented)
- **Python-level restrictions are not an operating-system security boundary.** The Python socket hook used for test
  runs where no Linux network namespace is available is bypassable and is not described as a network block. Test
  runs (only in `trusted_only` mode, only for folders marked as trusted code) run as your user with access to your
  files and, on Windows, the network. Untrusted code is not run at all.
- **Threads cannot be killed.** A cancelled tool thread stuck in a blocking call keeps running until the call
  returns; it can no longer change anything through JARVIS code (effect gate). The task shows "stopping" until then.
- Path checks, allowlists and policies run inside the JARVIS process. Malware running as your Windows user could
  read the same files and drive the desktop itself; JARVIS does not protect against a compromised account.
- The database (including run checkpoints, document text chunks and memories) is not encrypted at rest; use
  BitLocker / device encryption.
- Model-proposed plans are only as good as the model; approvals show exactly what will happen, but approving
  without reading is still possible.
- Domain lists match host names; a site can redirect, but every hop is re-checked.
- Desktop, browser and external-request effects cannot be verified after a crash; they are marked unknown and need a
  fresh approval before they are repeated.
- A model with an authorized, cloud-shared folder can read and summarize anything in that folder for the cloud.
- OCR-based redaction misses text OCR cannot read (tiny fonts, images of text in odd fonts).
- DNS rebinding is prevented by connection pinning only without a system proxy.
- UI Automation can type into an allowlisted app's embedded terminal (e.g. VS Code) — each keystroke action is
  approved individually and shows the exact text.

## 0.5.1
- After an interruption, an uncertain effect blocks every changing call on the same files, folder, desktop or browser
  session - whatever tool or argument spelling the model uses - until JARVIS can reconcile the real state or the owner
  approves again (card: "Changes something an interrupted action may already have changed - check first").
- Deliverables are parsed in the isolated, memory-capped worker; packages are checked for zip-slip names, declared
  sizes (zip bombs) and CRC before use; XML with DTDs is rejected.
- Timeline events carry only digests of operation identities, never paths; the diagnostics zip counts unsettled
  operations by tool only.

## 0.6.0 (security report for this checkpoint)
| Topic | Implementation | Evidence |
|---|---|---|
| Modes vs permissions | the mode manager has no access to scopes, approvals, autonomy or folders; switching modes cannot change them; Auto cannot enter or leave Private and keeps base privacy | `test_switching_modes_never_changes_permissions`, `test_auto_*` |
| Private mode | one egress guard checked at call time for cloud AI, web, browser, downloads, cloud speech, cloud vision, model downloads, network checks; tools that cannot run are hidden and refused before any approval; a running task pauses (`private_mode`), no provider fallback; refusals audited with the kind only (no URL) | socket-level monitor: no non-loopback connection attempted (`test_v6_private`) |
| Wake-word audio stream | WebSocket on 127.0.0.1 only; the handler itself checks loopback client, Host, Origin, session cookie and CSRF (the HTTP middleware does not cover WebSockets); refused when muted or not allowed by the mode; frame size and length limited; one hour per stream; nothing stored | `test_wake_stream_*` |
| Microphone | open only while push-to-talk or hands-free runs, with a visible indicator; global mute (dashboard, quick window, tray, Ctrl+Alt+M) closes it and makes the server refuse audio; hands-free never sends audio to a cloud engine (server-enforced) | `test_global_mute*`, `test_hands_free_never_sends_audio_to_a_cloud_engine`, `ui_check` |
| Wake-word models | downloaded only by the owner's command (`install.ps1 -HandsFree` / `wakeword_model.py fetch`), SHA-256 pinned, a changed file is refused; model downloads blocked in Private | `test_v6_voice` |
| Screen privacy | password managers and sign-in prompts are never captured as a window and are blacked out of larger captures, plus owner-chosen apps; owner-defined sensitive regions always black; masking happens before OCR and before storage; screen text stays untrusted data; cloud analysis still needs approval and is hidden in Private | `test_v6_screen` |
| Screen watch | started by the owner only (no model tool), max 30 min, one at a time, frames in memory only, visible banner, stops on STOP / mode policy / end; audited | `test_watch_*`, `ui_check` |
| Tray, hotkeys, quick window | same code paths as the dashboard (no extra permissions); STOP is one shared function; hotkeys owned by other programs are reported, never overridden; the quick window uses the same session + CSRF and shows no approvals | `test_v6_desktop`, `ui_check` |
| STOP reachability | every dialog has its own STOP strip because a modal dialog makes the rest of the page inert (a gap since 0.3, found in 0.6) | `ui_check` |
| New dependencies | optional extras only (onnxruntime, numpy, websockets, espeakng-loader, pystray), pinned in `constraints.txt`; not loaded in Light mode | `measure.py`, heavy-module check |

Residual risks added in 0.6.0:
- Private mode is enforced inside JARVIS, not by the operating system; a bug in a new outbound path would bypass it
  until a test covers it. There is no firewall rule.
- The browser streams microphone audio to the local server while hands-free waits for "Hey JARVIS"; any program
  running as your user on this computer could in principle also reach 127.0.0.1 - it still needs the session cookie
  and CSRF token.
- Screen exclusions depend on the window list (title/process) and OCR redaction on what OCR can read; an app that
  draws sensitive data inside another window is not recognized.
- The wake word may trigger on similar-sounding speech; it only opens listening, it does not run anything by itself.


## 0.7.0
- **Connected services:** off until the owner sets each one up; per-connector host allowlist, redirects checked and
  credentials never forwarded to another host, plain HTTP only to this computer, size caps; secrets in the OS
  credential store (no plain-file fallback), registered for redaction everywhere; writes always confirmed with the
  exact preview; results untrusted; writes never retried automatically; Private mode refuses them before asking.
- **OAuth:** PKCE (S256), single-use state valid 10 minutes; `/oauth/callback` is the only cross-site exception and
  only for GET; it can only complete a flow the owner started.
- **Inbound webhooks:** loopback only (Host and client checks as for every route), random token in the path
  (stored as SHA-256), optional HMAC, 256 KB, 120 calls/minute; unknown hook and wrong token give the same answer.
- **MCP servers and plugins:** off by default, owner-only configuration, no shells, minimal environment, tool review
  with change detection, argument schema check, confirmation per call by default, untrusted results, STOP kills,
  Private mode stops (sandbox on Linux only), plugin hashes checked at every start, archive extraction refuses
  links and path escapes. Residual risk (documented in the dashboard): an extension runs with the user's rights.
- **Workflows:** same policy as chat for every task; data from earlier steps/triggers always needs approval;
  interrupted external writes are never repeated automatically; approvals expire; loop protection and budgets.
- **Documents:** edits only inside authorized writable folders, diff preview, original kept (backup + undo or new
  file), refused if the file changed after the preview.
