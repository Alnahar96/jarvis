"""Measure JARVIS resource use as a real process (0.5, light mode evidence).

    python scripts/measure.py [--profile light|standard] [--docs 300] [--out measurements.json]

Starts `python -m app` with the offline provider on a temporary data folder, then measures:
startup time, memory (RSS) idle, indexing time and memory for N generated documents (txt/md/pdf/docx),
search latency, memory of the isolated document-parsing worker, and a chat round trip.
Numbers depend on the machine: run it on the Windows laptop for the figures that matter there.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import statistics
import sys
import tempfile
import time
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tests.e2e_harness import JarvisProcess  # noqa: E402

WORDS = ("Datenbank Statistik Mittelwert Varianz Netzwerk Protokoll Algorithmus Sortierung Graph Baum Klausur "
         "Vorlesung database statistics mean variance network protocol algorithm sorting graph tree exam lecture "
         "قاعدة بيانات إحصاء متوسط شبكة خوارزمية محاضرة امتحان").split()


def make_docs(folder: Path, count: int) -> None:
    import random

    from tests.docfixtures import make_docx, make_pdf

    rng = random.Random(7)
    for i in range(count):
        text = " ".join(rng.choice(WORDS) for _ in range(rng.randint(150, 600)))
        kind = i % 4
        if kind == 0:
            (folder / f"note_{i:04d}.txt").write_text(text, encoding="utf-8")
        elif kind == 1:
            (folder / f"summary_{i:04d}.md").write_text(f"# Topic {i}\n\n{text}", encoding="utf-8")
        elif kind == 2:
            make_pdf(folder / f"lecture_{i:04d}.pdf", [text[:1500], text[1500:3000] or "end"])
        else:
            make_docx(folder / f"paper_{i:04d}.docx", f"Paper {i}", [text])


def rss_mb(pid: int) -> float:
    import psutil

    return psutil.Process(pid).memory_info().rss / 1024 / 1024


def children_rss_mb(pid: int) -> float:
    import psutil

    return sum(c.memory_info().rss for c in psutil.Process(pid).children(recursive=True)) / 1024 / 1024


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--profile", default="light", choices=["light", "standard"])
    parser.add_argument("--docs", type=int, default=300)
    parser.add_argument("--out", default=None)
    parser.add_argument("--idle-check", action="store_true", help="wait for the parsing worker's idle exit")
    args = parser.parse_args()
    home = Path(tempfile.mkdtemp(prefix="jarvis-measure-"))
    docs = home / "files" / "docs"
    docs.mkdir(parents=True)
    make_docs(docs, args.docs)
    j = JarvisProcess(home, None, JARVIS_PROFILE=args.profile, JARVIS_PROVIDER="fake")
    result: dict[str, object] = {"profile": args.profile, "documents": args.docs,
                                 "machine": f"{platform.system()} {platform.release()} / {platform.machine()} / "
                                            f"{os.cpu_count()} logical CPUs / Python {platform.python_version()}"}
    t0 = time.monotonic()
    j.start()
    result["startup_s"] = round(time.monotonic() - t0, 2)
    time.sleep(1.0)
    assert j.proc is not None
    result["rss_idle_mb"] = round(rss_mb(j.proc.pid), 1)
    folder = j.post("/api/folders", {"path": str(docs), "label": "docs", "access": "read", "index_enabled": True})
    folder_id = folder.json()["folder"]["id"] if "folder" in folder.json() else folder.json()["id"]
    t0 = time.monotonic()
    indexed = j.post(f"/api/folders/{folder_id}/index").json()
    result["index_s"] = round(time.monotonic() - t0, 2)
    result["index_report"] = {k: indexed.get(k) for k in ("added", "updated", "errors", "files", "seconds")
                              if k in indexed}
    result["rss_after_index_mb"] = round(rss_mb(j.proc.pid), 1)
    result["isolated_worker_rss_mb"] = round(children_rss_mb(j.proc.pid), 1)
    latencies = []
    for query in ("Statistik Mittelwert", "network protocol", "خوارزمية", "Klausur Vorlesung", "graph tree",
                  "database", "Varianz", "sorting algorithm", "محاضرة امتحان", "exam"):
        t0 = time.monotonic()
        response = j.get("/api/files/search?q=" + urllib.parse.quote(query))
        latencies.append((time.monotonic() - t0) * 1000)
        assert response.status_code == 200, response.text
    result["search_ms_median"] = round(statistics.median(latencies), 1)
    result["search_ms_max"] = round(max(latencies), 1)
    t0 = time.monotonic()
    j.chat("what time is it")
    result["chat_roundtrip_ms"] = round((time.monotonic() - t0) * 1000, 1)
    result["rss_end_mb"] = round(rss_mb(j.proc.pid), 1)
    if args.idle_check:
        from app.config import Settings

        idle = Settings(_env_file=None, profile=args.profile).isolated_idle_s
        time.sleep(idle + 5)
        result["isolated_worker_rss_after_idle_mb"] = round(children_rss_mb(j.proc.pid), 1)
        result["rss_after_idle_mb"] = round(rss_mb(j.proc.pid), 1)
    j.stop()
    text = json.dumps(result, indent=2, ensure_ascii=False)
    print(text)
    if args.out:
        Path(args.out).write_text(text + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
