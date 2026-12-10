"""Embeddings for semantic-ish search.

- `HashingEmbedder` (default, local, no downloads, no GPU): signed feature hashing of word unigrams and
  character 3-grams over normalized text. It captures lexical and morphological similarity across
  Arabic/German/English word forms, NOT true meaning (synonyms/translations are not matched).
  It is honest-to-goodness lightweight: pure Python, ~1 ms per memory.
- `GeminiEmbedder` (opt-in): Google's gemini-embedding-001 via the configured key. Sends memory text to
  Google, so it requires JARVIS_MEMORY_ALLOW_EXTERNAL_EMBEDDINGS=true.
Vectors are stored as JSON: {"s": {index: weight}} (sparse) or {"d": [...]} (dense).
"""

from __future__ import annotations

import hashlib
import json
import math
from typing import Any

from .text import STOPWORDS, fold, light_stem

HASHING_MODEL = "hashing-v2"
DIMENSIONS = 2048


def _bucket(feature: str) -> tuple[int, float]:
    digest = hashlib.blake2b(feature.encode("utf-8"), digest_size=8).digest()
    value = int.from_bytes(digest, "little")
    return value % DIMENSIONS, (1.0 if (value >> 63) & 1 else -1.0)


def hashing_embed(text: str) -> dict[int, float]:
    words = [light_stem(w) for w in fold(text).split() if w and w not in STOPWORDS]
    vector: dict[int, float] = {}
    for word in words:
        index, sign = _bucket("w:" + word)
        vector[index] = vector.get(index, 0.0) + sign * 1.0
        padded = f"<{word}>"
        for i in range(len(padded) - 2):
            index, sign = _bucket("c:" + padded[i:i + 3])
            vector[index] = vector.get(index, 0.0) + sign * 0.35
    norm = math.sqrt(sum(v * v for v in vector.values()))
    if norm == 0:
        return {}
    return {i: round(v / norm, 5) for i, v in vector.items() if v != 0}


def encode(vector: dict[int, float] | list[float]) -> str:
    if isinstance(vector, dict):
        return json.dumps({"s": {str(k): v for k, v in vector.items()}}, separators=(",", ":"))
    return json.dumps({"d": [round(v, 6) for v in vector]}, separators=(",", ":"))


def decode(raw: str | None) -> dict[int, float] | list[float] | None:
    if not raw:
        return None
    try:
        data: Any = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if "s" in data:
        return {int(k): float(v) for k, v in data["s"].items()}
    if "d" in data:
        return [float(v) for v in data["d"]]
    return None


def cosine(a: dict[int, float] | list[float] | None, b: dict[int, float] | list[float] | None) -> float:
    if not a or not b or type(a) is not type(b):
        return 0.0
    if isinstance(a, dict) and isinstance(b, dict):
        if len(a) > len(b):
            a, b = b, a
        return sum(v * b.get(k, 0.0) for k, v in a.items())
    if isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        dot = sum(x * y for x, y in zip(a, b))
        na = math.sqrt(sum(x * x for x in a))
        nb = math.sqrt(sum(y * y for y in b))
        return dot / (na * nb) if na and nb else 0.0
    return 0.0
