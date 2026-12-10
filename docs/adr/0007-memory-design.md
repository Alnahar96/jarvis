# ADR 0007 — Memory: SQLite + FTS5 + local hashing embeddings, consent and authorization

Status: accepted (2026-12-10)

## Decision
One `memories` table with categories, provenance, timestamps, importance, sensitivity and a per-record
`allow_external` flag; FTS5 external-content index (LIKE fallback if FTS5 is missing); local signed
feature-hashing embeddings (word + char-3-gram, light Arabic stemming) stored as sparse JSON; hybrid ranking.
Notes stay the user-facing API and are mirrored into memory (cascade delete). Sensitive content needs consent,
secrets are refused, models may only save memories on explicit user request. Cloud models only receive
authorized, non-sensitive records, bounded in size, wrapped as untrusted data, injection-like records excluded.
Retention runs at startup and on demand (no background jobs).

## Consequences
+ Works offline on a weak laptop; no new infrastructure; privacy by default.
− Similarity is lexical/morphological, not semantic. A cloud embedding provider can be added later, but only
  with explicit consent because it sends memory text to the provider.
