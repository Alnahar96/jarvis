"""Measure multilingual retrieval with the REAL embedding model (0.5, audit finding AUDIT-005).

    python scripts/verify_embeddings.py [--out embeddings-report.json] [--no-dense]

Indexes the AR/DE/EN benchmark (tests/data/multilingual_benchmark.json: 8 topics x 3 languages, paraphrased
queries) in a temporary JARVIS index and measures, SEPARATELY for each retrieval method:

  keyword    SQLite FTS5 / BM25 (shared words only)
  character  local hashing vectors (character n-grams; word forms, no meaning)
  dense      the multilingual sentence model via fastembed (meaning; the only one that can cross languages)
  hybrid     the product's Reciprocal Rank Fusion of all of the above
  (AI query translation - "also_queries" written by the chat model - is deliberately NOT used here)

Metrics per method: Recall@1/@3/@5 and MRR, for "any relevant document" and for "relevant document in ANOTHER
language" (cross-language: the honest test of semantic retrieval), plus query latency, model load time, document
embedding time and the process memory. Needs `pip install -e ".[embeddings]" -c constraints.txt` and either
internet access to Hugging Face once, or an offline-installed model (scripts/embedding_model.py install).
"""

from __future__ import annotations

import argparse
import json
import platform
import resource
import statistics
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

METHODS = {"keyword": frozenset({"content"}), "character": frozenset({"semantic"}),
           "dense": frozenset({"meaning"}), "hybrid": None}


def rss_mb() -> float:
    try:
        import psutil

        return psutil.Process().memory_info().rss / 1024 / 1024
    except Exception:  # noqa: BLE001
        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024


def metrics(ranked_topics: list[list[tuple[str, str]]], queries: list[dict[str, Any]], *, cross: bool) -> dict[str, Any]:
    recall = {1: 0, 3: 0, 5: 0}
    rr = []
    for ranked, q in zip(ranked_topics, queries):
        relevant = [(doc_topic, lang) for doc_topic, lang in ranked]
        positions = [i for i, (topic, lang) in enumerate(relevant) if topic == q["topic"]
                     and (not cross or lang != q["lang"])]
        first = positions[0] + 1 if positions else None
        for k in recall:
            recall[k] += 1 if first is not None and first <= k else 0
        rr.append(1.0 / first if first else 0.0)
    n = len(queries)
    return {f"recall@{k}": round(v / n, 3) for k, v in recall.items()} | {"mrr": round(sum(rr) / n, 3)}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default=None)
    parser.add_argument("--no-dense", action="store_true", help="only the baselines (no model needed)")
    args = parser.parse_args()
    from app.config import Settings
    from app.db import Database
    from app.hub import build_hub
    from app.util import utc_now

    data = json.loads((ROOT / "tests" / "data" / "multilingual_benchmark.json").read_text("utf-8"))
    report: dict[str, Any] = {"machine": f"{platform.system()} {platform.release()} / {platform.machine()}",
                              "documents": len(data["docs"]), "queries": len(data["queries"]),
                              "ai_query_translation": "not used (measured separately from the model)"}
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        corpus = root / "corpus"
        corpus.mkdir()
        for doc in data["docs"]:
            (corpus / f"{doc['id']}.txt").write_text(doc["text"], encoding="utf-8")
        settings = Settings(_env_file=None, db_path=root / "data" / "jarvis.db", watch_interval_s=0,
                            embeddings="none" if args.no_dense else "local", isolate_parsing=False,
                            desktop_backend="off")
        db = Database(settings.resolved_db_path)
        db.migrate()
        hub = build_hub(settings, db, utc_now)
        folder = hub.folders.add(path=str(corpus), label="bench", access="read", external_ai=False)
        hub.index.refresh_folder(folder)
        dense_ok = False
        if not args.no_dense:
            if hub.index.dense is None:
                report["dense"] = {"available": False, "reason": "fastembed not installed (pip install -e '.[embeddings]')"}
            else:
                try:
                    import fastembed

                    report["fastembed_version"] = fastembed.__version__
                    before = rss_mb()
                    t0 = time.monotonic()
                    hub.index.dense.embed(["warm-up"])
                    report["model_load_s"] = round(time.monotonic() - t0, 2)
                    t0 = time.monotonic()
                    embedded = hub.index.embed_pending(time_budget_s=600)
                    report["embed_documents_s"] = round(time.monotonic() - t0, 2)
                    report["embedded_chunks"] = embedded
                    report["model_rss_delta_mb"] = round(rss_mb() - before, 1)
                    report["model"] = hub.index.dense.name
                    report["model_source"] = ("offline install" if hub.index.dense.local_model_dir()
                                              else "downloaded by fastembed")
                    dense_ok = True
                except Exception as exc:  # noqa: BLE001 - e.g. download blocked: report, do not hide
                    report["dense"] = {"available": False, "reason": f"{type(exc).__name__}: {str(exc)[:300]}"}
        topic_of = {d["id"]: (d["topic"], d["lang"]) for d in data["docs"]}
        results: dict[str, Any] = {}
        for method, only in METHODS.items():
            if method == "dense" and not dense_ok:
                continue
            ranked_all, latencies = [], []
            for q in data["queries"]:
                t0 = time.monotonic()
                hits = hub.index.search(q["text"], folder_ids=[folder.id], limit=10, only=only)
                latencies.append((time.monotonic() - t0) * 1000)
                ranked_all.append([topic_of[Path(h["path"]).stem] for h in hits])
            results[method] = {
                "any_language": metrics(ranked_all, data["queries"], cross=False),
                "cross_language": metrics(ranked_all, data["queries"], cross=True),
                "latency_ms_median": round(statistics.median(latencies), 1),
                "queries_without_any_hit": sum(1 for r in ranked_all if not r),
            }
        report["results"] = results
        report["semantic_retrieval_verified"] = bool(
            dense_ok and results.get("dense", {}).get("cross_language", {}).get("recall@5", 0) >= 0.8)
        report["note"] = ("semantic_retrieval_verified is true only when the real model ran here and found a relevant "
                          "document in another language within the top 5 for at least 80% of the queries")
    text = json.dumps(report, indent=2, ensure_ascii=False)
    print(text)
    if args.out:
        Path(args.out).write_text(text + "\n", encoding="utf-8")
    return 0 if (args.no_dense or dense_ok) else 2


if __name__ == "__main__":
    raise SystemExit(main())
