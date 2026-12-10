"""Intent routing.

- `rules` (default): deterministic multilingual keyword scoring. No model call, no cost.
- `hybrid`: rules first; if confidence is low and a real provider is active, ask the model once
  (forced `route_request` function call). Invalid output falls back to the rules result.
- `llm`: always ask the model once (can split a message into up to 3 subtasks).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from ..memory.text import fold
from ..providers.fake import parse_command
from .definitions import FAKE_TOOL_OWNER

_RULES: dict[str, list[tuple[re.Pattern[str], float]]] = {
    "personal_assistant": [
        (re.compile(r"\b(add|create|new) (a )?task\b|\btask(s)?\b|\btodo\b|\bremind me\b|\breminder\b"), 2.0),
        (re.compile(r"\b(what time|time is it|date today|schedule|appointment|calendar)\b"), 1.5),
        (re.compile(r"\baufgabe(n)?\b|\berinnere mich\b|\btermin\b|\buhrzeit\b|\bwie spat\b"), 2.0),
        (re.compile(r"(اضف مهمه|مهمه|مهام|ذكرني|موعد|كم الساعه|الوقت)"), 2.0),
    ],
    "memory": [
        (re.compile(r"\b(remember|memory|memories|forget|recall|what do you know about me|notes?)\b"), 2.0),
        (re.compile(r"\b(merke?|merk dir|gedachtnis|erinnerung(en)?|vergiss|notiz(en)?|was wei(ss|ß)t du uber mich)\b"), 2.0),
        (re.compile(r"(تذكر|ذاكره|الذاكره|ذكري|ذكريات|انس |ملاحظه|ملاحظات|ماذا تعرف عني)"), 2.0),
    ],
    "research": [
        (re.compile(r"\b(research|search the web|look up|find sources|sources|latest news|internet|online)\b"), 2.0),
        (re.compile(r"\b(recherch\w*|quellen|nachrichten|im internet|online suchen)\b"), 2.0),
        (re.compile(r"(ابحث عن|بحث عن|مصادر|الانترنت|انترنت|اخبار)"), 2.0),
    ],
    "study": [
        (re.compile(r"\b(study|learn|exam|quiz|flashcards?|lecture|homework|semester|course|revise|revision|"
                    r"explain|tutor|study plan)\b"), 1.5),
        (re.compile(r"\b(lern\w*|prufung\w*|klausur\w*|vorlesung|hausaufgabe\w*|studium|erklar\w*|ubung\w*)\b"), 1.5),
        (re.compile(r"(دراسه|ادرس|مذاكره|ذاكر|امتحان|اختبار|محاضره|واجب|اشرح|شرح|مراجعه ماده)"), 1.5),
    ],
    "developer": [
        (re.compile(r"\b(code|bug|error|exception|stack ?trace|traceback|python|javascript|typescript|sql|regex|"
                    r"function|compile|debug|refactor|git|docker|fastapi|api endpoint)\b"), 2.0),
        (re.compile(r"\b(fehlermeldung|programmier\w*|quellcode|debuggen|funktion)\b"), 2.0),
        (re.compile(r"(برمج|كود|خطا برمجي|داله|بايثون)"), 2.0),
    ],
}
_PRIORITY = ["personal_assistant", "memory", "study", "developer", "research"]


@dataclass
class Route:
    subtasks: list[tuple[str, str]]  # (agent, task text)
    method: str  # rules | fake_grammar | llm | rules_fallback
    confidence: float
    scores: dict[str, float] = field(default_factory=dict)

    def public(self) -> dict[str, object]:
        return {"method": self.method, "confidence": round(self.confidence, 2),
                "subtasks": [{"agent": a, "task": t[:200]} for a, t in self.subtasks]}


def rule_route(message: str, *, fake_provider: bool) -> Route:
    if "```" in message:
        return Route([("developer", message)], "rules", 0.9, {"developer": 3.0})
    if fake_provider:
        parsed = parse_command(message)
        if parsed.calls:
            owner = FAKE_TOOL_OWNER.get(parsed.calls[0][0], "personal_assistant")
            return Route([(owner, message)], "fake_grammar", 1.0, {owner: 1.0})
    text = fold(message)
    scores: dict[str, float] = {}
    for agent, patterns in _RULES.items():
        score = sum(weight for pattern, weight in patterns if pattern.search(text))
        if score:
            scores[agent] = score
    if not scores:
        return Route([("personal_assistant", message)], "rules", 0.3, {})
    best = max(scores.values())
    winners = [a for a in _PRIORITY if scores.get(a) == best]
    total = sum(scores.values())
    return Route([(winners[0], message)], "rules", best / total if total else 0.0, scores)
