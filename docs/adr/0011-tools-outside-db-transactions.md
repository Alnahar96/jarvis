# ADR 0011 — Non-transactional tools run outside database transactions

Status: accepted (2026-12-10)

## Context
0.2 tools ran inside one SQLite transaction (atomic with the idempotency key). File operations, OCR, browser
pages, desktop input and test runs take seconds to minutes and have side effects outside the database.
Holding a write transaction that long would block the whole app.

## Decision
Tools have `transactional=False` when they touch the outside world. They run via `asyncio.to_thread` with
`wait_for(spec.timeout_s)` and a child cancel token; the executor stores their idempotency key and result in short
separate transactions; read-only tools get one retry on transient errors, mutating ones none. Results must contain
verification evidence (`verified`, hashes, window found, exit code). A run is completed only when tool results
confirm success.

## Consequences
+ UI stays responsive; STOP and timeouts can interrupt long work.
− A crash between the side effect and storing the result can leave a done action unrecorded; the file journal,
  backups and audit events written before execution reduce this but do not make it atomic.
