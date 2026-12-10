# ADR 0016 — Hybrid retrieval and cross-language search

Status: accepted (2026-12-10)

## Decision
- Search fuses independent rankings with Reciprocal Rank Fusion (k = 60): file names, FTS5/BM25 keywords, local
  hashing vectors and, if enabled, dense multilingual vectors. No single score scale has to be calibrated.
- Cross-language retrieval without any download: agents pass the query translated into the other two languages
  (`also_queries`); only the short query text goes to the model, documents stay local.
- Optional dense multilingual embeddings (`JARVIS_EMBEDDINGS=local`, fastembed + ONNX Runtime,
  paraphrase-multilingual-MiniLM-L12-v2): local, CPU, model downloaded once by the owner. Not enabled by default
  (download size, CPU time on a low-end laptop). Cloud embeddings were rejected: they would send document text.
- Background watching polls authorized folders marked "watch" (size + mtime, time-budgeted passes) instead of OS
  change notifications: same behaviour on all drives, no new dependency.

## Consequences
+ Works offline with no new dependencies; better ranking when several signals agree.
− Without a model or the embedding extra, an Arabic query does not find a German-only document.
− The multilingual model could not be downloaded in the build workspace; it is tested with a simulated embedder.
