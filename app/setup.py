"""First-run setup wizard (0.4):  python -m app.setup   (install.ps1 runs it once).

Asks a few questions in English, German or Arabic and writes the answers to the private `.env` file next to the
project (a backup `.env.bak` is kept). API keys are typed hidden, written only to `.env` and never printed or
logged. Nothing is sent anywhere, except the optional connection test you can ask for at the end.
"""

from __future__ import annotations

import getpass
import json
import os
import re
import shutil
import sys
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parent.parent
ENV_PATH = ROOT / ".env"

TEXT: dict[str, dict[str, str]] = {
    "en": {
        "welcome": "JARVIS setup. Press Enter to keep the value in [brackets]. Nothing is sent anywhere.",
        "provider": "AI provider: 1 = offline only (no AI service), 2 = Google Gemini (free tier), 3 = Ollama "
                    "(local model on this PC), 4 = OpenAI (paid)",
        "gemini_note": "Gemini free tier: Google may use free-tier prompts to improve its products. Create a key at "
                       "aistudio.google.com (an AI subscription does not include API access).",
        "key": "Paste the API key (input is hidden, Enter keeps the current key)",
        "key_kept": "Key unchanged.",
        "key_saved": "Key saved to .env (not shown).",
        "key_invalid": "That does not look like an API key (too short or contains spaces). Not saved.",
        "openai_paid": "OpenAI is billed per request. Allow paid usage with a daily limit? (yes/no)",
        "daily_limit": "Daily cost limit in USD",
        "ollama_url": "Ollama address",
        "ollama_model": "Ollama model name (see 'ollama list')",
        "ollama_models": "Models found on this PC",
        "contact": "Optional contact (e-mail or URL) sent as User-Agent to Wikipedia for fair-use rate limits "
                   "(Enter = none)",
        "ocr_ok": "OCR: Tesseract found ({path}).",
        "ocr_missing": "OCR: Tesseract not found. For scanned PDFs/screenshots install it: winget install "
                       "--id UB-Mannheim.TesseractOCR (then tick German + Arabic language data), or see "
                       "docs/WINDOWS_SETUP.md.",
        "embeddings": "Multilingual search (Arabic/German/English) with a local model is installed. Enable it? "
                      "(downloads a few hundred MB once) (yes/no)",
        "folder": "A first folder JARVIS may read (read-only, e.g. your study folder). Enter = skip",
        "folder_ok": "Folder authorized (read-only): {label}",
        "folder_bad": "Folder not authorized: {reason}",
        "watch": "Re-index this folder automatically when files change? (yes/no)",
        "test": "Test the AI connection now? (yes/no)",
        "test_ok": "Connection OK.",
        "test_fail": "Connection test failed: {reason}",
        "done": "Saved to {path}. Start JARVIS with start.ps1 (or: python -m app).",
        "yes": "yes",
    },
    "de": {
        "welcome": "JARVIS-Einrichtung. Enter übernimmt den Wert in [Klammern]. Es wird nichts gesendet.",
        "provider": "KI-Anbieter: 1 = nur offline (kein KI-Dienst), 2 = Google Gemini (Gratisstufe), 3 = Ollama "
                    "(lokales Modell auf diesem PC), 4 = OpenAI (kostenpflichtig)",
        "gemini_note": "Gemini-Gratisstufe: Google darf Eingaben der Gratisstufe zur Produktverbesserung nutzen. "
                       "Schlüssel unter aistudio.google.com erstellen (ein KI-Abo enthält keinen API-Zugang).",
        "key": "API-Schlüssel einfügen (Eingabe unsichtbar, Enter behält den aktuellen)",
        "key_kept": "Schlüssel unverändert.",
        "key_saved": "Schlüssel in .env gespeichert (nicht angezeigt).",
        "key_invalid": "Das sieht nicht wie ein API-Schlüssel aus (zu kurz oder mit Leerzeichen). Nicht gespeichert.",
        "openai_paid": "OpenAI kostet pro Anfrage. Kostenpflichtige Nutzung mit Tageslimit erlauben? (ja/nein)",
        "daily_limit": "Tageslimit in USD",
        "ollama_url": "Ollama-Adresse",
        "ollama_model": "Ollama-Modellname (siehe 'ollama list')",
        "ollama_models": "Gefundene Modelle auf diesem PC",
        "contact": "Optionaler Kontakt (E-Mail oder URL) im User-Agent für Wikipedia (faire Limits). Enter = keiner",
        "ocr_ok": "OCR: Tesseract gefunden ({path}).",
        "ocr_missing": "OCR: Tesseract nicht gefunden. Für gescannte PDFs/Screenshots installieren: winget install "
                       "--id UB-Mannheim.TesseractOCR (Deutsch + Arabisch auswählen), siehe docs/WINDOWS_SETUP.md.",
        "embeddings": "Mehrsprachige Suche (Arabisch/Deutsch/Englisch) mit lokalem Modell ist installiert. "
                      "Einschalten? (lädt einmalig einige hundert MB) (ja/nein)",
        "folder": "Ein erster Ordner, den JARVIS lesen darf (nur lesen, z. B. Studienordner). Enter = überspringen",
        "folder_ok": "Ordner freigegeben (nur lesen): {label}",
        "folder_bad": "Ordner nicht freigegeben: {reason}",
        "watch": "Diesen Ordner bei Änderungen automatisch neu indizieren? (ja/nein)",
        "test": "KI-Verbindung jetzt testen? (ja/nein)",
        "test_ok": "Verbindung OK.",
        "test_fail": "Verbindungstest fehlgeschlagen: {reason}",
        "done": "Gespeichert in {path}. JARVIS mit start.ps1 starten (oder: python -m app).",
        "yes": "ja",
    },
    "ar": {
        "welcome": "إعداد JARVIS. اضغط Enter للإبقاء على القيمة بين [القوسين]. لا يُرسل أي شيء.",
        "provider": "مزود الذكاء الاصطناعي: 1 = بدون اتصال فقط، 2 = Google Gemini (الفئة المجانية)، 3 = Ollama "
                    "(نموذج محلي على هذا الحاسوب)، 4 = OpenAI (مدفوع)",
        "gemini_note": "فئة Gemini المجانية: قد تستخدم Google المدخلات لتحسين منتجاتها. أنشئ مفتاحًا في "
                       "aistudio.google.com (الاشتراك لا يشمل الوصول إلى الواجهة البرمجية).",
        "key": "الصق مفتاح API (الإدخال مخفي، Enter يُبقي المفتاح الحالي)",
        "key_kept": "المفتاح دون تغيير.",
        "key_saved": "تم حفظ المفتاح في .env (لا يُعرض).",
        "key_invalid": "لا يبدو هذا مفتاح API (قصير جدًا أو يحتوي على مسافات). لم يُحفظ.",
        "openai_paid": "OpenAI مدفوع لكل طلب. السماح بالاستخدام المدفوع مع حد يومي؟ (نعم/لا)",
        "daily_limit": "الحد اليومي بالدولار",
        "ollama_url": "عنوان Ollama",
        "ollama_model": "اسم نموذج Ollama (انظر 'ollama list')",
        "ollama_models": "النماذج الموجودة على هذا الحاسوب",
        "contact": "جهة اتصال اختيارية (بريد أو رابط) تُرسل في User-Agent إلى ويكيبيديا. Enter = لا شيء",
        "ocr_ok": "التعرف الضوئي: تم العثور على Tesseract ({path}).",
        "ocr_missing": "التعرف الضوئي: لم يتم العثور على Tesseract. للتثبيت: winget install --id "
                       "UB-Mannheim.TesseractOCR (اختر الألمانية والعربية)، انظر docs/WINDOWS_SETUP.md.",
        "embeddings": "البحث متعدد اللغات بنموذج محلي مثبت. تفعيله؟ (يُنزّل بضع مئات من الميغابايت مرة واحدة) (نعم/لا)",
        "folder": "أول مجلد يُسمح لـ JARVIS بقراءته (قراءة فقط). Enter = تخطٍ",
        "folder_ok": "تم السماح بالمجلد (قراءة فقط): {label}",
        "folder_bad": "لم يُسمح بالمجلد: {reason}",
        "watch": "إعادة فهرسة هذا المجلد تلقائيًا عند تغيّر الملفات؟ (نعم/لا)",
        "test": "اختبار الاتصال الآن؟ (نعم/لا)",
        "test_ok": "الاتصال يعمل.",
        "test_fail": "فشل اختبار الاتصال: {reason}",
        "done": "تم الحفظ في {path}. شغّل JARVIS عبر start.ps1 (أو: python -m app).",
        "yes": "نعم",
    },
}
_YES = {"y", "yes", "j", "ja", "نعم", "1"}


@dataclass
class WizardIO:
    ask: Callable[[str], str] = input
    secret: Callable[[str], str] = getpass.getpass
    say: Callable[[str], None] = print
    lines: list[str] = field(default_factory=list)


def read_env(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8").splitlines() if path.exists() else []


def env_value(lines: list[str], key: str) -> str | None:
    for line in lines:
        m = re.match(rf"^\s*{re.escape(key)}\s*=(.*)$", line)
        if m:
            return m.group(1).strip()
    return None


def set_env(lines: list[str], key: str, value: str) -> list[str]:
    """Replace an active KEY= line or append it; comments and other lines stay as they are."""
    if "\n" in value or "\r" in value:
        raise ValueError("newline in value")
    out, done = [], False
    for line in lines:
        if re.match(rf"^\s*{re.escape(key)}\s*=", line):
            if not done:
                out.append(f"{key}={value}")
                done = True
            continue
        out.append(line)
    if not done:
        if "# --- setup wizard ---" not in out:
            out += ["", "# --- setup wizard ---"]
        out.append(f"{key}={value}")
    return out


def write_env(path: Path, lines: list[str]) -> None:
    if path.exists():
        shutil.copy2(path, path.with_suffix(".bak"))
    tmp = path.with_suffix(".tmp")
    tmp.write_text("\n".join(lines).rstrip("\n") + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _yes(answer: str) -> bool:
    return answer.strip().lower() in _YES


def _key_ok(key: str) -> bool:
    return len(key) >= 20 and not re.search(r"\s", key) and key.isprintable()


def ollama_models(url: str) -> list[str]:
    from .providers.ollama import is_local

    if not is_local(url):
        return []
    try:
        with urllib.request.urlopen(url.rstrip("/") + "/api/tags", timeout=3) as response:  # noqa: S310 (local)
            data = json.loads(response.read().decode("utf-8"))
        return [m.get("name") for m in data.get("models", []) if isinstance(m, dict)]
    except (OSError, ValueError):
        return []


def run_wizard(io: WizardIO, env_path: Path = ENV_PATH, *, lang: str | None = None,
               db_path: Path | None = None) -> dict[str, Any]:
    """Interactive setup. Returns a summary without secrets (used by tests and install.ps1)."""
    if lang is None:
        lang = (io.ask("Language / Sprache / اللغة (en/de/ar) [en]: ").strip().lower() or "en")[:2]
    lang = lang if lang in TEXT else "en"
    T = TEXT[lang]
    io.say(T["welcome"])
    lines = read_env(env_path) or read_env(env_path.parent / ".env.example")
    summary: dict[str, Any] = {"language": lang}

    def ask(key: str, current: str | None = None, **fmt: Any) -> str:
        default = f" [{current}]" if current else ""
        answer = io.ask(f"{T[key].format(**fmt)}{default}: ").strip()
        return answer or (current or "")

    choice = ask("provider", {"fake": "1", "gemini": "2", "ollama": "3", "openai": "4"}.get(
        env_value(lines, "JARVIS_PROVIDER") or "fake", "1"))
    provider = {"1": "fake", "2": "gemini", "3": "ollama", "4": "openai"}.get(choice, "fake")
    if provider == "gemini":
        io.say(T["gemini_note"])
        key = io.secret(T["key"] + ": ").strip()
        if key and _key_ok(key):
            lines = set_env(lines, "JARVIS_GEMINI_API_KEY", key)
            io.say(T["key_saved"])
        elif key:
            io.say(T["key_invalid"])
            provider = "fake" if not env_value(lines, "JARVIS_GEMINI_API_KEY") else provider
        else:
            io.say(T["key_kept"])
            provider = provider if env_value(lines, "JARVIS_GEMINI_API_KEY") else "fake"
    elif provider == "openai":
        if _yes(ask("openai_paid")):
            key = io.secret(T["key"] + ": ").strip()
            if key and _key_ok(key):
                lines = set_env(lines, "JARVIS_OPENAI_API_KEY", key)
                io.say(T["key_saved"])
            limit = ask("daily_limit", env_value(lines, "JARVIS_DAILY_COST_LIMIT_USD") or "1.0")
            try:
                limit_value = max(0.1, min(50.0, float(limit)))
            except ValueError:
                limit_value = 1.0
            lines = set_env(lines, "JARVIS_ALLOW_PAID_USAGE", "true")
            lines = set_env(lines, "JARVIS_DAILY_COST_LIMIT_USD", f"{limit_value:g}")
            if not env_value(lines, "JARVIS_OPENAI_API_KEY"):
                provider = "fake"
        else:
            provider = "fake"
    elif provider == "ollama":
        url = ask("ollama_url", env_value(lines, "JARVIS_OLLAMA_URL") or "http://127.0.0.1:11434")
        found = ollama_models(url)
        if found:
            io.say(f"{T['ollama_models']}: {', '.join(found[:10])}")
        model = ask("ollama_model", env_value(lines, "JARVIS_OLLAMA_MODEL") or (found[0] if found else ""))
        if re.fullmatch(r"[A-Za-z0-9._:/\-]{1,100}", model or "") and re.fullmatch(r"https?://[^\s]{3,190}", url):
            lines = set_env(lines, "JARVIS_OLLAMA_URL", url)
            lines = set_env(lines, "JARVIS_OLLAMA_MODEL", model)
        else:
            provider = "fake"
    lines = set_env(lines, "JARVIS_PROVIDER", provider)
    summary["provider"] = provider

    contact = ask("contact", env_value(lines, "JARVIS_WEB_CONTACT"))
    if contact and len(contact) <= 120 and contact.isprintable():
        lines = set_env(lines, "JARVIS_WEB_CONTACT", contact)
    summary["web_contact"] = bool(contact)

    tesseract = _find_tesseract(env_value(lines, "JARVIS_TESSERACT_CMD"))
    io.say(T["ocr_ok"].format(path=tesseract) if tesseract else T["ocr_missing"])
    summary["ocr"] = bool(tesseract)

    from .files.embeddings import FastEmbedEmbedder

    if FastEmbedEmbedder.installed() and _yes(ask("embeddings")):
        lines = set_env(lines, "JARVIS_EMBEDDINGS", "local")
        summary["embeddings"] = "local"

    write_env(env_path, lines)
    folder = ask("folder")
    if folder:
        summary["folder"] = _authorize(io, T, folder, env_path, db_path, watch=_yes(ask("watch")))
    if provider != "fake" and _yes(ask("test")):
        summary["connection"] = _test_connection(io, T, env_path)
    io.say(T["done"].format(path=env_path))
    (_data_dir(env_path, db_path) / ".setup-done").write_text("ok\n", encoding="utf-8")
    return summary


def _data_dir(env_path: Path, db_path: Path | None) -> Path:
    path = (db_path.parent if db_path else env_path.parent / "data")
    path.mkdir(parents=True, exist_ok=True)
    return path


def _find_tesseract(configured: str | None) -> str | None:
    for candidate in [configured, shutil.which("tesseract"), r"C:\Program Files\Tesseract-OCR\tesseract.exe",
                      os.path.expandvars(r"%LOCALAPPDATA%\Programs\Tesseract-OCR\tesseract.exe")]:
        if candidate and os.path.isfile(candidate):
            return candidate
    return None


def _settings(env_path: Path, db_path: Path | None) -> Any:
    from .config import Settings

    extra = {"db_path": db_path} if db_path else {}
    return Settings(_env_file=str(env_path), **extra)


def _authorize(io: WizardIO, T: dict[str, str], folder: str, env_path: Path, db_path: Path | None,
               *, watch: bool) -> dict[str, Any]:
    from .db import Database
    from .permissions.paths import FolderError, FolderStore
    from .util import utc_now

    settings = _settings(env_path, db_path)
    db = Database(settings.resolved_db_path)
    db.migrate()
    store = FolderStore(db, utc_now, [settings.resolved_data_dir, env_path])
    try:
        added = store.add(path=folder, label=None, access="read", external_ai=False)
        if watch:
            added = store.update(added.id, watch=True)
    except FolderError as exc:
        io.say(T["folder_bad"].format(reason=exc.code))
        return {"authorized": False, "reason": exc.code}
    io.say(T["folder_ok"].format(label=added.label))
    return {"authorized": True, "label": added.label, "watch": added.watch}


def _test_connection(io: WizardIO, T: dict[str, str], env_path: Path) -> bool:
    import asyncio

    from .providers.manager import ProviderManager
    from .settings_store import SettingsStore

    try:
        settings = _settings(env_path, None)
        from .db import Database
        from .util import utc_now

        db = Database(settings.resolved_db_path)
        db.migrate()
        manager = ProviderManager(settings, SettingsStore(db, utc_now))
        result = asyncio.run(manager.check(settings.provider))
        ok = bool(result.get("reachable"))
        io.say(T["test_ok"] if ok else T["test_fail"].format(reason=result))
        return ok
    except Exception as exc:  # noqa: BLE001 - report, never show secrets
        io.say(T["test_fail"].format(reason=type(exc).__name__))
        return False


def main() -> int:
    if not sys.stdin.isatty():
        print("Run this setup in an interactive terminal (it asks questions).")
        return 2
    run_wizard(WizardIO())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
