# ADR 0004 — Approvals, idempotency and partial results

Status: accepted (2026-12-10)

## Approvals
Protected tools (`delete_note`, `clear_history`) never run inside a chat turn. The orchestrator stores a
`pending_actions` row: random ID (`apr_…`), canonical args JSON + SHA-256 hash, session binding, language,
expiry (`JARVIS_APPROVAL_TTL_S`, default 300 s). The target is shown before confirming (e.g. the note text).
`POST /api/approvals/{id}` accepts only `{session_id, decision}`; it checks existence (404), session (403),
one-time status (409), expiry (409), args hash (409), then atomically flips the status and executes the
tool in the same transaction (savepoint around the tool). The UI's "Clear history" button uses
`DELETE /api/sessions/{id}` after a browser confirmation dialog that names the session (allowed by blueprint 06).

## Idempotency
The UI sends an `Idempotency-Key` per message. The complete chat response is stored under `chat:<key>`
with a request hash: a retry returns the stored response (`Idempotent-Replay: true`), a different request
with the same key gets 409. Each mutating tool call also stores `tool:<key>:<round>:<index>` **in the same
transaction** as its change, so a crash between tool commit and response cannot cause a duplicate.
Safe reads are retried once on transient DB errors; mutations are never retried.

## Partial results and provider failures
If the provider fails/times out/exceeds the budget **before** any action ran → HTTP 503 (429 for budget).
If it fails **after** actions ran → HTTP 200 with `partial: true`, `error_code`, the list of actions that
really executed, and a system-written reply saying so. Hitting the 4-round limit is reported the same way.
