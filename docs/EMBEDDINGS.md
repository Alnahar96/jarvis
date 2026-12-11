# Multilingual retrieval: status, benchmark, offline model (0.5)

## Status: NOT verified
JARVIS can use a multilingual sentence model (`sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2` through
fastembed 0.9.1 / ONNX Runtime, CPU, 384 dimensions, about 220 MB) so that an Arabic question finds a German
document. **This has not been measured with the real model**: the build environment cannot reach Hugging Face
(HTTP 403). Until the benchmark below has run with the model, JARVIS does not claim semantic cross-language search.

## What each retrieval method can and cannot do (measured)
`scripts/verify_embeddings.py` indexes 24 short documents (8 topics in Arabic, German and English) and asks 24
paraphrased questions that avoid the documents' words. Each method is measured on its own:

| Method | What it matches | Recall@5, any language | Recall@5, *other* language |
|---|---|---|---|
| keyword (SQLite FTS5 / BM25) | shared words | 0.708 | 0.125 |
| character (local hashing vectors) | word forms (character n-grams) | 0.458 | 0.000 |
| hybrid without the model (product default) | both, fused | 0.708 | 0.125 |
| dense model | meaning | **not run here** | **not run here** |
| AI query translations (`also_queries` written by the chat model) | translations | not part of this benchmark (depends on the chat model) | |

So without the model, JARVIS has **no** cross-language retrieval except when the chat model adds translated queries.
Full numbers (also Recall@1/3, MRR, latency): `docs/measurements-embeddings-baselines.json`.

## How to verify it (pick one)
1. **GitHub Actions**: run the workflow `ci` manually with `embeddings = true`. The job downloads the model, runs the
   benchmark (`embeddings-report.json`) and packs the model for offline use (`jarvis-embedding-model.zip`).
2. **Laptop with internet access**:
   ```powershell
   powershell -ExecutionPolicy Bypass -File .\install.ps1 -Embeddings
   .venv\Scripts\python scripts\verify_embeddings.py --out embeddings-report.json
   ```
3. **Offline** (Hugging Face blocked on the JARVIS computer): on any computer with internet
   `python scripts/embedding_model.py fetch --out jarvis-embedding-model.zip`, copy the zip, then on the JARVIS
   computer `python scripts/embedding_model.py install jarvis-embedding-model.zip` (every file is checked against
   the SHA-256 manifest; a modified file is refused) and run `scripts/verify_embeddings.py`.

The report's `semantic_retrieval_verified` is true only if the real model ran and found a relevant document **in
another language** in the top 5 for at least 80% of the questions. Then set `JARVIS_EMBEDDINGS=local` in `.env`.

## Cost on a light laptop (to be measured)
The report records model load time, the time to embed the documents and the extra memory of the model. Expect a few
hundred MB of extra RAM while the model is loaded; it is loaded only when `JARVIS_EMBEDDINGS=local`.
