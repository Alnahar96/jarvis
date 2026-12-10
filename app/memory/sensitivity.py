"""Detects sensitive personal information before it is stored (English, German, Arabic).

- level "secret": credentials and payment card numbers -> never stored.
- level "sensitive": health, finances, identity documents, beliefs, sexual orientation, private address
  -> stored only after explicit consent, never shared with cloud providers by default.
Heuristic and deliberately cautious: false positives only cost one confirmation click.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_AR = r"[ء-ي]"


def _ar(*words: str) -> str:
    # Arabic word with optional attached prefixes (و ب ل ف + ال), not part of a longer word.
    return r"(?<!" + _AR + r")(?:[وبلف])?(?:ال)?(?:" + "|".join(words) + r")(?!" + _AR + r")"


@dataclass(frozen=True)
class Sensitivity:
    level: str  # none | sensitive | secret
    category: str | None = None


_SECRET = [
    re.compile(r"\bsk-[A-Za-z0-9_\-]{8,}"),
    re.compile(r"\bAIza[0-9A-Za-z_\-]{20,}"),
    re.compile(r"(?i)\b(password|passwort|kennwort|pin|api[\s_-]?key|access[\s_-]?token|secret)\b\s*(is|ist|:|=)\s*\S+"),
    re.compile(_ar("كلمة المرور", "كلمة السر", "الرقم السري") + r"\s*[:=]?\s*\S+"),
]
_CARD = re.compile(r"\b(?:\d[ -]?){13,19}\b")

_SENSITIVE: dict[str, list[re.Pattern[str]]] = {
    "health": [
        re.compile(r"(?i)\b(diagnos\w*|illness|disease|depress\w*|anxiety disorder|medication|therapy|therapist|"
                   r"cancer|diabetes|pregnan\w*|allerg\w*|blood pressure)\b"),
        re.compile(r"(?i)\b(krank\w*|diagnose\w*|medikament\w*|therapie\w*|depression\w*|schwanger\w*|allergi\w*|"
                   r"diabetes|krebs|blutdruck)\b"),
        re.compile(_ar("مرض", "مريض", "تشخيص", "دواء", "أدوية", "ادوية", "اكتئاب", "حامل", "حساسية", "سكري", "سرطان",
                       "علاج نفسي", "ضغط الدم")),
    ],
    "financial": [
        re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]){11,30}\b"),  # IBAN
        re.compile(r"(?i)\b(salary|income|debts?|loan|bank account|credit score)\b"),
        re.compile(r"(?i)\b(gehalt|einkommen|schulden|kredit|kontonummer|bankkonto)\b"),
        re.compile(_ar("راتب", "راتبي", "دخل", "ديون", "قرض", "حساب بنكي")),
    ],
    "identity_document": [
        re.compile(r"(?i)\b(passport|social security|national id|tax id|driver'?s licen[cs]e)\b"),
        re.compile(r"(?i)\b(reisepass|personalausweis|steuer-?id|steueridentifikationsnummer|führerschein|aufenthaltstitel)\b"),
        re.compile(_ar("جواز السفر", "رقم الهوية", "الهوية الوطنية", "رقم الإقامة", "الإقامة")),
    ],
    "beliefs": [
        re.compile(r"(?i)\b(my religion|political party|i vote[ds]?|voted for)\b"),
        re.compile(r"(?i)\b(meine religion|partei|ich wähle|gewählt)\b"),
        re.compile(_ar("ديني", "ديانتي", "حزب")),
    ],
    "sexual_orientation": [
        re.compile(r"(?i)\b(gay|lesbian|bisexual|transgender|sexual orientation)\b"),
        re.compile(r"(?i)\b(schwul|lesbisch|bisexuell|sexuelle orientierung)\b"),
        re.compile(_ar("مثلي", "ميول جنسية")),
    ],
    "private_address": [
        re.compile(r"(?i)\b(home address|my address|i live at)\b"),
        re.compile(r"(?i)\b(wohnadresse|meine adresse|ich wohne in der)\b"),
        re.compile(_ar("عنواني", "عنوان منزلي", "عنوان السكن")),
    ],
}


def _luhn(digits: str) -> bool:
    total = 0
    for index, char in enumerate(reversed(digits)):
        value = int(char)
        if index % 2 == 1:
            value *= 2
            if value > 9:
                value -= 9
        total += value
    return total % 10 == 0


def classify(text: str) -> Sensitivity:
    for pattern in _SECRET:
        if pattern.search(text):
            return Sensitivity("secret", "credential")
    for match in _CARD.finditer(text):
        digits = re.sub(r"\D", "", match.group())
        if 13 <= len(digits) <= 19 and _luhn(digits):
            return Sensitivity("secret", "payment_card")
    for category, patterns in _SENSITIVE.items():
        if any(p.search(text) for p in patterns):
            return Sensitivity("sensitive", category)
    return Sensitivity("none")


_EXPLICIT_REMEMBER = re.compile(
    r"(?i)\b(remember|memorize|save|note|keep in mind|merke?|merk dir|speicher\w*|notier\w*|vergiss nicht)\b"
    r"|^\s*(preference|my preference|project|project note|vorliebe|präferenz|projekt|projektnotiz)\s*[:：]"
    r"|^\s*(?:تفضيل|أفضلي|افضلي|مشروع)\s*[:：]"
    r"|" + _ar("تذكر", "تذكّر", "احفظ", "سجل", "لا تنس", "لا تنسى"),
)


def explicit_remember_intent(user_message: str) -> bool:
    """True if the user's own message explicitly asks to remember/save something."""
    return bool(_EXPLICIT_REMEMBER.search(user_message))
