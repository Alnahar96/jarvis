"""0.4 knowledge system: watched folders, hybrid RRF search, cross-language retrieval (query variants and the
optional dense multilingual embeddings), persistent vectors. The dense model is SIMULATED here (a deterministic
concept embedder): the real multilingual model cannot be downloaded in the build workspace.
"""

from __future__ import annotations

import os
import time
from pathlib import Path

from fastapi.testclient import TestClient

from .v3helpers import V3, Script, call, text

CONCEPTS = {
    "exam": ("klausur", "prüfung", "exam", "امتحان", "الامتحان"),
    "date": ("termin", "datum", "date", "موعد", "متى"),
    "food": ("rezept", "kochen", "recipe", "طبخ", "وصفة", "الأرز"),
    "database": ("datenbank", "database", "قاعدة", "البيانات"),
}


class ConceptEmbedder:
    """Simulated multilingual embedder: words of the same concept in AR/DE/EN map to the same dimension."""

    name = "test:concepts"
    error = None

    def __init__(self) -> None:
        self.calls = 0

    def embed(self, texts: list[str]) -> list[list[float]]:
        self.calls += 1
        out = []
        for value in texts:
            low = value.lower()
            out.append([0.05] + [float(sum(low.count(w) for w in words)) for words in CONCEPTS.values()])
        return out


def _corpus(env: V3) -> Path:
    uni = env.folder("uni", access="read")
    (uni / "klausur.txt").write_text("Die Klausur im Fach Datenbanken findet am 12. Februar statt. Termin der Prüfung: "
                                     "Raum B204.", encoding="utf-8")
    (uni / "rezept.txt").write_text("وصفة طبخ الأرز مع الدجاج والخضار", encoding="utf-8")
    (uni / "notes.md").write_text("# Notes\nGeneral remarks about the semester and the library opening hours.",
                                  encoding="utf-8")
    return uni


def test_query_variants_find_documents_in_other_languages(tmp_path: Path) -> None:
    env = V3(tmp_path)
    _corpus(env)
    index = env.hub.index
    index.refresh_folder(env.hub.folders.by_label("uni"))
    plain = index.search("متى موعد الامتحان")
    assert not plain or plain[0]["path"] != "uni/klausur.txt"  # local search cannot translate by itself
    hits = index.search("متى موعد الامتحان", variants=["Wann ist die Klausur Prüfung Termin", "exam date"])
    assert hits[0]["path"] == "uni/klausur.txt"
    assert "cross_language" in hits[0]["match"] and hits[0]["page"] is not None


def test_dense_multilingual_embeddings_retrieve_across_languages_simulated(tmp_path: Path) -> None:
    env = V3(tmp_path)
    _corpus(env)
    index = env.hub.index
    index.dense = ConceptEmbedder()
    report = index.refresh_folder(env.hub.folders.by_label("uni"))
    assert report.embedded >= 3  # vectors computed for every chunk and stored
    with env.hub.db.read() as conn:
        assert conn.execute("SELECT COUNT(*) FROM doc_vectors WHERE model = 'test:concepts'").fetchone()[0] >= 3
    hits = index.search("متى موعد الامتحان")  # Arabic question, German document, no translation given
    assert hits[0]["path"] == "uni/klausur.txt" and "meaning" in hits[0]["match"]
    assert index.search("Kochrezept")[0]["path"] == "uni/rezept.txt"  # German question, Arabic document
    # chunks for answering also use the dense vectors (excerpts, never the whole document)
    doc_ids = [d["id"] for d in [index.doc_by_path(env.hub.guard.resolve("uni/klausur.txt"))] if d]
    chunks = index.relevant_chunks(doc_ids, "امتحان", max_chars=500)
    assert chunks and "Klausur" in chunks[0]["text"]


def test_missing_dense_model_falls_back_to_local_search(tmp_path: Path) -> None:
    class Broken:
        name = "test:broken"
        error = None

        def embed(self, texts: list[str]) -> list[list[float]]:
            raise OSError("model download blocked")

    env = V3(tmp_path)
    _corpus(env)
    env.hub.index.dense = Broken()
    env.hub.index.refresh_folder(env.hub.folders.by_label("uni"))
    hits = env.hub.index.search("Klausur Datenbanken")
    assert hits[0]["path"] == "uni/klausur.txt" and env.hub.index.dense.error == "OSError"


def test_hybrid_fusion_prefers_documents_matched_in_several_ways(tmp_path: Path) -> None:
    env = V3(tmp_path)
    uni = env.folder("uni", access="read")
    (uni / "datenbanken-skript.txt").write_text("Datenbanken: Normalformen und Schlüssel.", encoding="utf-8")
    (uni / "other.txt").write_text("Ein Text über Datenbanken im Allgemeinen und Netze.", encoding="utf-8")
    env.hub.index.refresh_folder(env.hub.folders.by_label("uni"))
    hits = env.hub.index.search("datenbanken")
    assert hits[0]["path"] == "uni/datenbanken-skript.txt"
    assert {"name", "content"} <= set(hits[0]["match"]) and hits[0]["score"] == 1.0


def test_watched_folder_picks_up_new_changed_and_deleted_files(tmp_path: Path) -> None:
    env = V3(tmp_path, watch_interval_s=3600)
    uni = env.folder("uni", access="read")
    folder = env.hub.folders.by_label("uni")
    response = env.patch(f"/api/folders/{folder.id}", {"watch": True})
    assert response.json()["folder"]["watch"] is True
    watcher = env.hub.extras["watcher"]
    (uni / "a.txt").write_text("Erste Notiz über Statistik.", encoding="utf-8")
    first = watcher.scan_once()
    assert first["folders"][0]["added"] == 1
    assert env.hub.index.search("Statistik")[0]["path"] == "uni/a.txt"
    time.sleep(0.01)
    (uni / "a.txt").write_text("Geänderte Notiz über Wahrscheinlichkeit.", encoding="utf-8")
    os.utime(uni / "a.txt", (time.time() + 5, time.time() + 5))
    (uni / "b.txt").write_text("Zweite Notiz.", encoding="utf-8")
    second = watcher.scan_once()["folders"][0]
    assert second["updated"] == 1 and second["added"] == 1
    assert env.hub.index.search("Wahrscheinlichkeit")[0]["path"] == "uni/a.txt"
    (uni / "b.txt").unlink()
    assert watcher.scan_once()["folders"][0]["removed"] == 1
    assert env.hub.folders.get(folder.id).last_scan_at is not None
    # unwatched folders are never touched by the watcher
    env.patch(f"/api/folders/{folder.id}", {"watch": False})
    (uni / "c.txt").write_text("neu", encoding="utf-8")
    assert watcher.scan_once()["folders"] == []


def test_watcher_thread_runs_only_while_the_app_runs(tmp_path: Path) -> None:
    env = V3(tmp_path, watch_interval_s=3600)
    watcher = env.hub.extras["watcher"]
    assert not watcher.running()  # tests and imports never start background work
    with TestClient(env.app):
        assert watcher.running()
    assert not watcher.running()
    off = V3(tmp_path / "off", watch_interval_s=0)
    with TestClient(off.app):
        assert not off.hub.extras["watcher"].running()


def test_search_tool_passes_model_translations_as_variants(tmp_path: Path) -> None:
    provider = Script(call("search_files", query="موعد الامتحان", also_queries=["Klausur Termin", "exam date"]),
                      text("Found it."))
    env = V3(tmp_path, provider)
    _corpus(env)
    reply = env.b.ok("ابحث عن ملفات موعد الامتحان")
    hits = reply["actions"][0]["result"]["results"]
    assert hits[0]["path"] == "uni/klausur.txt" and "cross_language" in hits[0]["match"]
