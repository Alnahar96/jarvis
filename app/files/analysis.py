"""Deterministic, local document analysis: extractive summaries with page references, key terms, structured
facts (dates, deadlines, e-mails, amounts, definitions), course-material analysis and document comparison.

These run without any AI provider and cost nothing. A real model can then turn the extracted facts into
prose in another language - receiving only these compact results, not the documents.
"""

from __future__ import annotations

import difflib
import math
import re
from collections import Counter
from typing import Any

from ..memory.embeddings import cosine, hashing_embed
from ..memory.text import STOPWORDS, fold, light_stem

_SENT_SPLIT = re.compile(r"(?<=[.!?؟。])\s+|\n{2,}|\n(?=[-•*\d]+[.)]?\s)")
_EXTRA_STOP = {
    "the", "and", "for", "with", "that", "this", "are", "was", "from", "have", "has", "not", "but", "can", "will",
    "der", "die", "das", "und", "ist", "mit", "von", "für", "ein", "eine", "den", "dem", "des", "auf", "zu", "im",
    "sich", "nicht", "werden", "wird", "sind", "auch", "als", "bei", "oder", "wie", "aus", "nach", "einer",
    "في", "من", "على", "إلى", "عن", "مع", "هذا", "هذه", "التي", "الذي", "أن", "كان", "ما", "لا", "هو", "هي",
    "page", "seite", "slide", "folie",
}


def _terms(text: str) -> list[str]:
    words = re.findall(r"[^\W\d_][\w\-]{2,}", fold(text))
    return [light_stem(w) for w in words if w not in STOPWORDS and w not in _EXTRA_STOP and len(w) > 2]


def key_terms(text: str, n: int = 15) -> list[str]:
    counts = Counter(_terms(text))
    # Keep the most common original spelling for display.
    display: dict[str, Counter[str]] = {}
    for word in re.findall(r"[^\W\d_][\w\-]{2,}", text):
        stem = light_stem(fold(word))
        if stem in counts:
            display.setdefault(stem, Counter())[word] += 1
    ranked = [stem for stem, c in counts.most_common(n * 2) if c >= 2] or [s for s, _ in counts.most_common(n)]
    return [display[s].most_common(1)[0][0] if s in display else s for s in ranked[:n]]


def split_sentences(text: str) -> list[str]:
    parts = [" ".join(p.split()) for p in _SENT_SPLIT.split(text)]
    return [p for p in parts if 25 <= len(p) <= 600]


def extractive_summary(chunks: list[dict[str, Any]], *, max_sentences: int = 7) -> list[dict[str, Any]]:
    """Score sentences by term frequency, position and length; return them in document order with pages."""
    sentences: list[tuple[str, Any, int]] = []
    for index, chunk in enumerate(chunks):
        if chunk.get("kind") == "table":
            continue
        for sentence in split_sentences(chunk["text"]):
            sentences.append((sentence, chunk.get("page"), index))
    if not sentences:
        return []
    freq = Counter(t for s, _, _ in sentences for t in set(_terms(s)))
    total = len(sentences)
    scored = []
    seen_hashes: set[str] = set()
    for order, (sentence, page, chunk_index) in enumerate(sentences):
        terms = _terms(sentence)
        if not terms:
            continue
        key = " ".join(sorted(set(terms)))[:120]
        if key in seen_hashes:  # repeated headers/footers
            continue
        seen_hashes.add(key)
        score = sum(math.log(1 + freq[t]) for t in set(terms)) / (len(set(terms)) ** 0.6)
        score *= 1.25 if order < max(3, total // 10) else 1.0
        score *= 0.7 if len(sentence) < 50 else 1.0
        scored.append((score, order, sentence, page))
    top = sorted(scored, reverse=True)[:max_sentences]
    return [{"text": s, "page": p} for _, _, s, p in sorted(top, key=lambda x: x[1])]


_DATE_PATTERNS = [
    re.compile(r"\b(\d{1,2})\.(\d{1,2})\.(\d{2,4})\b"),
    re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b"),
    re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{2,4})\b"),
    re.compile(r"\b\d{1,2}\.?\s+(januar|februar|märz|april|mai|juni|juli|august|september|oktober|november|"
               r"dezember|january|february|march|may|june|july|october|december)\s+\d{4}\b", re.IGNORECASE),
]
_DEADLINE = re.compile(r"(abgabe|frist|deadline|due|prüfung|klausur|exam|submission|einsendeschluss|"
                       r"موعد التسليم|الامتحان|آخر موعد)", re.IGNORECASE)
_EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")
_URL = re.compile(r"https?://[^\s<>\"')]+")
_AMOUNT = re.compile(r"(?:€|eur|usd|\$)\s?\d[\d.,]*|\d[\d.,]*\s?(?:€|eur|euro|usd|\$)", re.IGNORECASE)
_DEFINITION = re.compile(r"^(?P<term>[^\n:]{2,60}?)\s*(?::|\bist (?:ein|eine|der|die|das)\b|\bis (?:a|an|the)\b|"
                         r"\bbezeichnet\b|\bdescribes\b|\bهو\b|\bهي\b)\s*(?P<def>.{10,240})$", re.IGNORECASE | re.MULTILINE)
_EXERCISE = re.compile(r"^\s*((aufgabe|übung|exercise|task|question|frage|تمرين|سؤال)\s*\d+[^\n]{0,120})",
                       re.IGNORECASE | re.MULTILINE)
_OBJECTIVE = re.compile(r"(lernziel|learning objective|learning outcome|kompetenz|ziel(e)? der veranstaltung|"
                        r"الأهداف)[^\n]{0,200}", re.IGNORECASE)


def structured_info(chunks: list[dict[str, Any]]) -> dict[str, Any]:
    dates, deadlines, emails, urls, amounts, definitions, exercises, objectives = [], [], set(), set(), [], [], [], []
    for chunk in chunks:
        text, page = chunk["text"], chunk.get("page")
        for pattern in _DATE_PATTERNS:
            for match in pattern.finditer(text):
                line = _line_around(text, match.start())
                window = " ".join(text[max(0, match.start() - 120):match.end() + 20].split())  # wrapped PDF lines
                entry = {"date": match.group(0), "context": (line if len(line) > 30 else window)[:160], "page": page}
                (deadlines if _DEADLINE.search(window) else dates).append(entry)
        emails.update(_EMAIL.findall(text))
        urls.update(u.rstrip(".,;") for u in _URL.findall(text))
        for match in _AMOUNT.finditer(text):
            amounts.append({"amount": match.group(0), "context": _line_around(text, match.start())[:160], "page": page})
        for match in _DEFINITION.finditer(text):
            term = match.group("term").strip(" -•*")
            if 1 <= len(term.split()) <= 6 and not term[0].isdigit():
                definitions.append({"term": term, "definition": match.group("def").strip()[:240], "page": page})
        for match in _EXERCISE.finditer(text):
            exercises.append({"title": " ".join(match.group(1).split())[:140], "page": page})
        for match in _OBJECTIVE.finditer(text):
            objectives.append({"text": " ".join(match.group(0).split())[:220], "page": page})
    return {
        "deadlines": _dedupe(deadlines, "date")[:20], "dates": _dedupe(dates, "date")[:30],
        "emails": sorted(emails)[:20], "urls": sorted(urls)[:30], "amounts": amounts[:20],
        "definitions": _dedupe(definitions, "term")[:30], "exercises": _dedupe(exercises, "title")[:30],
        "learning_objectives": objectives[:10],
    }


def _line_around(text: str, pos: int) -> str:
    start = text.rfind("\n", 0, pos) + 1
    end = text.find("\n", pos)
    return " ".join(text[start:end if end >= 0 else len(text)].split())


def _dedupe(items: list[dict[str, Any]], key: str) -> list[dict[str, Any]]:
    seen, out = set(), []
    for item in items:
        k = str(item[key]).lower()
        if k not in seen:
            seen.add(k)
            out.append(item)
    return out


def study_overview(doc: dict[str, Any], chunks: list[dict[str, Any]]) -> dict[str, Any]:
    """University-material view: outline, key terms, definitions, exercises, deadlines, learning objectives."""
    text = "\n".join(c["text"] for c in chunks if c.get("kind") != "table")
    info = structured_info(chunks)
    return {
        "document": doc["path"], "title": doc.get("title"), "language": doc.get("language"),
        "pages": doc.get("pages"), "unit": doc.get("unit"), "outline": doc.get("outline", [])[:30],
        "key_terms": key_terms(text, 20), "summary": extractive_summary(chunks, max_sentences=6),
        "definitions": info["definitions"][:15], "exercises": info["exercises"][:15],
        "deadlines": info["deadlines"][:10], "learning_objectives": info["learning_objectives"],
    }


def compare(doc_a: dict[str, Any], text_a: str, doc_b: dict[str, Any], text_b: str) -> dict[str, Any]:
    terms_a, terms_b = set(key_terms(text_a, 40)), set(key_terms(text_b, 40))
    sim = cosine(hashing_embed(text_a[:50_000]), hashing_embed(text_b[:50_000]))
    lines_a = [line for line in text_a.splitlines() if line.strip()][:4000]
    lines_b = [line for line in text_b.splitlines() if line.strip()][:4000]
    matcher = difflib.SequenceMatcher(None, lines_a, lines_b, autojunk=False)
    diff = list(difflib.unified_diff(lines_a, lines_b, fromfile=doc_a["path"], tofile=doc_b["path"], n=1,
                                     lineterm=""))
    outline_a = {o["title"].lower() for o in doc_a.get("outline", [])}
    outline_b = {o["title"].lower() for o in doc_b.get("outline", [])}
    return {
        "a": doc_a["path"], "b": doc_b["path"],
        "content_similarity": round(sim, 3), "line_similarity": round(matcher.ratio(), 3),
        "identical": text_a == text_b,
        "shared_terms": sorted(terms_a & terms_b)[:25], "only_in_a": sorted(terms_a - terms_b)[:20],
        "only_in_b": sorted(terms_b - terms_a)[:20],
        "sections_only_in_a": sorted(outline_a - outline_b)[:20], "sections_only_in_b": sorted(outline_b - outline_a)[:20],
        "diff_excerpt": diff[:80], "diff_lines": len(diff),
        "size_chars": [len(text_a), len(text_b)],
    }
