"""Optional dense multilingual embeddings for document retrieval (0.4).

Default: none. Search then uses SQLite FTS5 (keywords) and the local hashing embeddings (character n-grams), which
match word forms but not translations. With `JARVIS_EMBEDDINGS=local` JARVIS loads a multilingual sentence model
through `fastembed` (ONNX Runtime, CPU, optional extra `.[embeddings]`): Arabic, German and English text about the
same thing gets similar vectors, so a German question finds an Arabic note and vice versa.

Everything runs on this machine. The model files are downloaded once from Hugging Face by fastembed into
`data/models` (about 220 MB); after that no network access is needed. Where Hugging Face is blocked, the model
can be installed offline from a verified zip (scripts/embedding_model.py). Vectors are stored in `doc_vectors`.

0.5 status: the integration is tested with simulated vectors only. Real multilingual retrieval quality is
measured by scripts/verify_embeddings.py and has NOT been verified in the development environment (the model
download was blocked there). See docs/EMBEDDINGS.md.
"""

from __future__ import annotations

import logging
import math
import threading
import time
from array import array
from typing import Any, Protocol

log = logging.getLogger("jarvis.embeddings")

DEFAULT_MODEL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"


class DenseEmbedder(Protocol):
    name: str

    def embed(self, texts: list[str]) -> list[list[float]]: ...


def normalize(vector: list[float]) -> list[float]:
    norm = math.sqrt(sum(x * x for x in vector)) or 1.0
    return [x / norm for x in vector]


def pack(vector: list[float]) -> bytes:
    return array("f", normalize(vector)).tobytes()


def unpack(blob: bytes) -> array:
    values = array("f")
    values.frombytes(blob)
    return values


def similarity(a: Any, b: Any) -> float:
    """Cosine similarity of two normalized vectors."""
    return float(sum(x * y for x, y in zip(a, b)))


class FastEmbedEmbedder:
    """Multilingual sentence embeddings via fastembed/ONNX Runtime (loaded on first use)."""

    def __init__(self, model: str, cache_dir: str, threads: int = 2) -> None:
        self.model = model
        self.name = f"fastembed:{model}"
        self.cache_dir = cache_dir
        self.threads = threads
        self._impl: Any = None
        self._lock = threading.Lock()
        self.error: str | None = None

    @staticmethod
    def installed() -> bool:
        try:
            import fastembed  # noqa: F401
        except ImportError:
            return False
        return True

    def local_model_dir(self) -> str | None:
        """0.5: a model installed offline (scripts/embedding_model.py install) - used without any download."""
        import os

        folder = os.path.join(self.cache_dir, safe_name(self.model))
        return folder if os.path.isfile(os.path.join(folder, "manifest.json")) else None

    def _load(self) -> Any:
        with self._lock:
            if self._impl is None:
                from fastembed import TextEmbedding

                local = self.local_model_dir()
                if local is not None:
                    self._impl = TextEmbedding(model_name=self.model, cache_dir=self.cache_dir, threads=self.threads,
                                               specific_model_path=local, local_files_only=True)
                elif getattr(self, "local_files_only", False):
                    # 0.6 private mode: no download - load from the cache only (fails if it is not there)
                    self._impl = TextEmbedding(model_name=self.model, cache_dir=self.cache_dir, threads=self.threads,
                                               local_files_only=True)
                else:
                    self._impl = TextEmbedding(model_name=self.model, cache_dir=self.cache_dir, threads=self.threads)
        return self._impl

    def embed(self, texts: list[str]) -> list[list[float]]:
        impl = self._load()
        out = [[float(x) for x in vec] for vec in impl.embed([t[:2000] for t in texts], batch_size=16)]
        self._last_used = time.monotonic()
        return out

    def unload_if_idle(self, idle_s: float) -> bool:
        """0.6: free the model after `idle_s` without use; it loads again on the next request."""
        with self._lock:
            if self._impl is None or time.monotonic() - getattr(self, "_last_used", 0.0) < idle_s:
                return False
            self._impl = None
        import gc

        gc.collect()
        return True


def safe_name(model: str) -> str:
    return "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in model)


def build_dense(settings: Any) -> DenseEmbedder | None:
    if getattr(settings, "embeddings", "none") != "local":
        return None
    if not FastEmbedEmbedder.installed():
        log.warning("JARVIS_EMBEDDINGS=local but fastembed is not installed (pip install -e \".[embeddings]\")")
        return None
    return FastEmbedEmbedder(settings.embedding_model, str(settings.data_path("models")), settings.embedding_threads)


def status(settings: Any, dense: DenseEmbedder | None) -> dict[str, Any]:
    mode = getattr(settings, "embeddings", "none")
    return {"mode": mode, "active": dense is not None, "model": getattr(dense, "name", None),
            "installed": FastEmbedEmbedder.installed() if mode == "local" else None,
            "error": getattr(dense, "error", None)}
