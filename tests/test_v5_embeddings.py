"""0.5 AUDIT-005: what can be verified about multilingual retrieval WITHOUT the real model, and the tooling that
verifies it WITH the model. The real-model measurement is scripts/verify_embeddings.py (CI job 'embeddings')."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def test_baselines_do_not_retrieve_across_languages() -> None:
    """Measured: keyword and character similarity cannot find documents in another language. Any cross-language
    capability must therefore come from the dense model (or from AI query translations, measured separately)."""
    out = subprocess.run([sys.executable, "scripts/verify_embeddings.py", "--no-dense"], cwd=ROOT,
                         capture_output=True, text=True, timeout=300)
    assert out.returncode == 0, out.stderr
    report = json.loads(out.stdout)
    assert report["semantic_retrieval_verified"] is False
    for method in ("keyword", "character"):
        assert report["results"][method]["cross_language"]["recall@5"] <= 0.25
        assert report["results"][method]["any_language"]["recall@5"] >= 0.4  # they do work within a language


def test_pinned_fastembed_lists_the_configured_model() -> None:
    fastembed = pytest.importorskip("fastembed")
    from fastembed import TextEmbedding

    from app.files.embeddings import DEFAULT_MODEL

    models = {m["model"] if isinstance(m, dict) else m.model: m for m in TextEmbedding.list_supported_models()}
    assert DEFAULT_MODEL in models
    record = models[DEFAULT_MODEL]
    dim = record["dim"] if isinstance(record, dict) else record.dim
    assert dim == 384 and fastembed.__version__ == "0.9.1"


def test_offline_install_refuses_a_tampered_model(tmp_path: Path) -> None:
    pytest.importorskip("fastembed")
    files = {"model_optimized.onnx": b"not really a model", "tokenizer.json": b"{}"}
    archive = tmp_path / "model.zip"
    manifest = {"model": "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2", "fastembed": "0.9.1", "dim": 384,
                "files": {n: hashlib.sha256(b).hexdigest() for n, b in files.items()}}
    with zipfile.ZipFile(archive, "w") as zf:
        for n, b in files.items():
            zf.writestr(n, b + (b"tampered" if n == "tokenizer.json" else b""))
        zf.writestr("manifest.json", json.dumps(manifest))
    out = subprocess.run([sys.executable, "scripts/embedding_model.py", "install", str(archive), "--data-dir",
                          str(tmp_path / "data")], cwd=ROOT, capture_output=True, text=True, timeout=120)
    assert out.returncode == 1 and "does not match the manifest" in out.stderr
    assert not (tmp_path / "data" / "models").exists()
