# Memory architecture

Everything lives in the existing SQLite database. No PostgreSQL, no vector database, no GPU.

## Record model (`memories`)
| Field | Meaning |
|---|---|
| category | `conversation` (session summaries) · `preference` · `semantic` (facts) · `episodic` (events) · `project` · `task` (task/reminder actions) |
| content, search_text | original text; normalized text (+ light Arabic stems) for FTS5 |
| content_hash | normalized hash for exact-duplicate detection |
| provenance | `user_explicit`, `user_confirmed`, `conversation_summary`, `system_action`, `model_suggested`, `migrated_note` |
| source_ref, note_id, session_id | origin (note, request, session); notes and their memory are deleted together |
| importance, access_count, last_accessed_at | ranking signals |
| sensitive, sensitivity | consent-gated categories (health, financial, identity document, beliefs, sexual orientation, private address) |
| allow_external | the owner's authorization for cloud models to see this record (default **off**) |
| embedding, embedding_model | local `hashing-v2` sparse vector |
| created_at, updated_at, expires_at | timestamps (UTC) and optional expiry |

## Retrieval and ranking
1. Candidates: FTS5 `bm25` matches (OR of tokens + 5-letter prefixes) plus all records up to 2,000
   (else FTS hits + 300 most recent). Without FTS5 a LIKE-style token overlap is used.
2. Score = 0.45·semantic (cosine of local embeddings) + 0.30·lexical (normalized bm25) + 0.10·recency
   (half-life 30 days) + 0.10·importance + 0.05·usage (+0.03 preferences). Records with no textual relation
   are never returned.
3. Prompt context (real models only): up to 3 authorized **preferences** (standing context) + top-k
   query matches (k=5) + the session summary, capped at 1,200 characters, wrapped in
   `<data source="memory">` and declared as reference data, not instructions. Records that look like prompt
   injections are excluded and counted in the audit log.

The hashing embedder (word unigrams + character 3-grams, signed feature hashing, 2048 dims) captures
lexical/morphological similarity across Arabic, German and English word forms — **not** synonyms or
translations. A regression test guards against Arabic article prefixes ("ال") creating false similarity.
For real semantic search, a configurable embedding provider (Gemini `gemini-embedding-001`) exists in the
adapter but is not wired into retrieval in 0.2 (it would send memory text to Google).

## Writing memories
| Path | Behaviour |
|---|---|
| `remember: …` / notes | note + linked memory; exact duplicates not re-saved |
| `save_memory` tool (model) | allowed only if the user's own message explicitly asks to remember; otherwise a consent card |
| sensitive content (any path) | explicit consent required; stored with `sensitive=1`, never shared by default |
| passwords, API keys, payment card numbers | refused (never stored) |
| successful task actions | `task`/`episodic` memories with provenance `system_action` |
| long conversations | extractive summary per session after 30 messages (`JARVIS_SUMMARIZER=provider` uses the model) |
| near duplicates | cosine ≥ 0.93 in the same category → existing record returned |

## Privacy controls (UI → Memory, Settings → Memory & privacy)
Inspect, search, filter, add, edit (linked note follows), delete (with confirmation), per-memory cloud
toggle, bulk share/revoke (never sensitive), retention now, JSON export of memories/notes/tasks.

## Retention (no background jobs)
Applied at startup and on demand: messages 90 days, system-action memories 180 days, conversation summaries
365 days, audit 365 days, usage 400 days, idempotency keys 7 days, decided approvals 7 days; preferences,
facts, projects, notes and tasks are kept until you delete them. `0` = keep forever.
