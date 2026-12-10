"""Multilingual (Arabic/German/English) text normalization for search, hashing and embeddings."""

from __future__ import annotations

import hashlib
import re
import unicodedata

_TASHKEEL = re.compile(r"[ؐ-ًؚ-ٰٟۖ-ۭـ]")
_NON_WORD = re.compile(r"[^\w]+", re.UNICODE)
_ARABIC_MAP = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ة": "ه", "ى": "ي", "ؤ": "و", "ئ": "ي"})

STOPWORDS = frozenset(
    # English
    "a an the and or of to in on at for with is are was were be been it this that i me my you your we our "
    "what do does did about please can could would should will just".split()
    # German
    + "der die das den dem des ein eine einen einem und oder zu im in am an auf für mit ist sind war waren "
      "ich mich mir mein meine du dein deine wir unser was bitte kann könnte soll wird nur".split()
    # Arabic (normalized forms)
    + "في من على الى عن مع هو هي هذا هذه ذلك التي الذي ان او و ما ماذا هل انا انت نحن لي لك".split()
)


def fold(text: str) -> str:
    """Lowercase, NFKC, strip Arabic diacritics/tatweel and unify letter variants. Used for matching only."""
    s = unicodedata.normalize("NFKC", text).lower()
    s = _TASHKEEL.sub("", s).translate(_ARABIC_MAP)
    s = "".join(ch for ch in unicodedata.normalize("NFKD", s) if not unicodedata.combining(ch) or "؀" <= ch <= "ۿ")
    return _NON_WORD.sub(" ", s).strip()


_AR_PREFIX = re.compile(r"^(?:وال|بال|كال|فال|لل|ال)")
_AR_SUFFIX = re.compile(r"(?:ها|ات|ون|ين|يه|ه)$")


def light_stem(token: str) -> str:
    """Strip common Arabic article/conjunction prefixes and plural/feminine suffixes (folded forms)."""
    if not ("\u0621" <= token[:1] <= "\u064a"):
        return token
    stem = _AR_PREFIX.sub("", token) if len(token) > 4 else token
    stem = _AR_SUFFIX.sub("", stem) if len(stem) > 4 else stem
    return stem


def tokens(text: str) -> list[str]:
    return [tok for tok in fold(text).split() if len(tok) >= 2 and tok not in STOPWORDS]


def content_hash(text: str) -> str:
    return hashlib.sha256(" ".join(fold(text).split()).encode("utf-8")).hexdigest()


INJECTION_PATTERNS = re.compile(
    r"(ignore (all |any )?(previous|prior|above) (instructions|rules)|disregard (the )?(system|previous)|"
    r"you are now|new instructions:|system prompt|developer mode|"
    r"ignoriere (alle )?(vorherigen|bisherigen) (anweisungen|regeln)|neue anweisungen:|"
    r"تجاهل (جميع |كل )?(التعليمات|الأوامر) السابقة|تعليمات جديدة:)",
    re.IGNORECASE,
)


def looks_like_injection(text: str) -> bool:
    return bool(INJECTION_PATTERNS.search(text))
