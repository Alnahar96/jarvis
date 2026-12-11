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
from .definitions import owner_for_tool

_PATH = re.compile(r"(?:^|[\s\"'(])[\w\-]+[/\\][^\s\"']*\.[A-Za-z0-9]{1,5}\b")
_CODE_EXTS = frozenset({"py", "js", "ts", "tsx", "jsx", "java", "c", "h", "cpp", "hpp", "cs", "go", "rs", "rb", "php",
                        "sh", "ps1", "sql", "kt", "swift", "vue", "css", "scss", "toml", "ipynb"})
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
_RULES.update({
    "file_intelligence": [
        (re.compile(r"\b(files?|folders?|documents?|pdfs?|docx|xlsx|pptx|spreadsheet|duplicates?|organi[sz]e|"
                    r"rename|move|copy|zip|archive|extract)\b"), 2.0),
        (re.compile(r"\b(datei\w*|ordner|dokument\w*|duplikat\w*|ordnen|aufraumen|umbenennen|verschieben|kopieren|"
                    r"archiv|entpacken)\b"), 2.0),
        (re.compile(r"(ملف|ملفات|مجلد|مستند|مستندات|مكرر|نظم|رتب|انقل|انسخ|ارشيف)"), 2.0),
        (re.compile(r"\b(duplicates?|duplikat\w*|organi[sz]e (my |the )?(files|folder|documents)|ordnerstruktur)\b|(مكرره|الملفات المكرره)"), 3.0),
        (re.compile(r"\b(pdf|docx|xlsx|pptx|txt|md|csv|json|xml|ya?ml|html?|zip|png|jpe?g)\b"), 2.0),
        # 0.4: an explicit request to search files beats date/exam/search words of other agents
        (re.compile(r"\b(find|search|locate) (my |the |all )?(files|documents|pdfs|folders?)\b|"
                    r"\b(dateien|dokumente) (suchen|finden)\b|\bsuche? (nach )?(dateien|dokumenten)\b|"
                    r"(ابحث|فتش|جد) (عن|في) (ملف|ملفات|مستند|مستندات|المجلد|مجلد)"), 2.0),
    ],
    "computer_control": [
        (re.compile(r"\b(open|launch|start) (vs ?code|visual studio code|notepad|explorer|calculator|word|excel|"
                    r"powerpoint|the app|app|application)\b|\b(windows?|minimi[sz]e|maximi[sz]e|volume|clipboard)\b"), 2.5),
        (re.compile(r"\b(offne|starte) (vs ?code|notepad|editor|explorer|rechner|word|excel|powerpoint)\b|"
                    r"\b(fenster|minimieren|maximieren|lautstarke|zwischenablage)\b"), 2.5),
        (re.compile(r"(افتح (vs ?code|برنامج|تطبيق|المفكره)|شغل (برنامج|تطبيق)|نافذه|النوافذ|مستوى الصوت|الحافظه)"), 2.5),
        (re.compile(r"\b(open|launch|start|offne|starte)\s+(vs ?code|visual studio code)\b|افتح\s+(vs ?code|visual studio code)"), 4.0),
    ],
    "vision": [
        (re.compile(r"\b(screen|screenshot|on my screen|active window|displayed|what do you see)\b"), 2.5),
        (re.compile(r"\b(bildschirm\w*|screenshot|aktive\w* fenster|angezeigt\w*)\b"), 2.5),
        (re.compile(r"\b(active window|aktive\w* fenster|displayed error|angezeigte\w* \w*fehler)\b|(النافذه النشطه)"), 2.0),
        (re.compile(r"(الشاشه|شاشتي|لقطه شاشه|النافذه النشطه|المعروض)"), 2.5),
    ],
    "browser": [
        (re.compile(r"\b(fill (in|out) the form|web form|in the browser|on the website|click the link)\b"), 2.5),
        (re.compile(r"\b(formular|im browser|auf der webseite)\b"), 2.5),
        (re.compile(r"(النموذج|في المتصفح|على الموقع)"), 2.5),
    ],
    "system": [
        (re.compile(r"\b(cpu|ram|memory usage|disk space|battery|system status|processes|not responding)\b"), 2.5),
        (re.compile(r"\b(arbeitsspeicher|festplatte|akku|systemstatus|auslastung|prozesse|reagiert nicht)\b"), 2.5),
        (re.compile(r"(المعالج|الذاكره العشوائيه|البطاريه|حاله النظام|مساحه القرص|لا يستجيب)"), 2.5),
    ],
})
_RULES["study"].append((re.compile(r"\b(universit\w*|uni|lecture notes|slides|vorlesung\w*|skript|folien)\b|(جامع\w*|محاضر\w*)"), 2.5))
_RULES["developer"].append((re.compile(r"\b(project structure|repository|repo|run (the )?tests|unit tests|pytest|"
                                       r"projektstruktur|tests ausfuhren)\b|(المشروع|الاختبارات)"), 2.0))
_RULES["research"].append((re.compile(r"\bhttps?\b|\bwww\b|\b(download|herunterladen)\b|(نزل|تنزيل)"), 2.0))
_RULES["research"].append((re.compile(r"\b(report with (sources|citations)|technical topic|bericht mit quellen)\b|"
                                      r"(تقرير مع مصادر|ابحث في الانترنت)"), 2.5))
_PRIORITY = ["personal_assistant", "memory", "study", "computer_control", "vision", "system", "developer",
             "file_intelligence", "browser", "research"]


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
            owner = owner_for_tool(parsed.calls[0][0])
            return Route([(owner, message)], "fake_grammar", 1.0, {owner: 1.0})
    # 0.5: words inside an explicit path ("notes/todo.txt") are names, not intents: score the text without them
    # and let the path itself count for files (documents) or code (source files).
    paths = _PATH.findall(message)
    text = fold(_PATH.sub(" ", message))
    scores: dict[str, float] = {}
    for agent, patterns in _RULES.items():
        score = sum(weight for pattern, weight in patterns if pattern.search(text))
        if score:
            scores[agent] = score
    if paths:
        ext = paths[0].rsplit(".", 1)[-1].lower()
        agent = "developer" if ext in _CODE_EXTS else "file_intelligence"
        scores[agent] = scores.get(agent, 0.0) + 2.0
    if not scores:
        return Route([("personal_assistant", message)], "rules", 0.3, {})
    best = max(scores.values())
    winners = [a for a in _PRIORITY if scores.get(a) == best]
    total = sum(scores.values())
    return Route([(winners[0], message)], "rules", best / total if total else 0.0, scores)
