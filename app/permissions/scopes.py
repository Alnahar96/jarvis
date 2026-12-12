"""Permission scopes (0.3). Enforced in application code before every tool execution.

Each tool declares the scopes it needs (statically, plus argument-dependent scopes such as
EXTERNAL_DATA_TRANSFER when content would go to a cloud model). The owner sets a mode per scope:

  off    the capability is disabled: every tool needing it is denied
  ask    every use needs an explicit, expiring, one-time approval bound to the exact arguments
  allow  no extra confirmation (the tool's own permission and guards still apply)

Some scopes can never be set to "allow" (deleting files, sending data to external services, running code,
writing into web pages, controlling mouse and keyboard).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum

from ..db import Database
from ..util import Clock, iso


class Scope(StrEnum):
    FILE_READ = "FILE_READ"
    FILE_WRITE = "FILE_WRITE"
    FILE_DELETE = "FILE_DELETE"
    APP_LAUNCH = "APP_LAUNCH"
    DESKTOP_CONTROL = "DESKTOP_CONTROL"
    SCREEN_CAPTURE = "SCREEN_CAPTURE"
    BROWSER_READ = "BROWSER_READ"
    BROWSER_WRITE = "BROWSER_WRITE"
    CODE_EXECUTION = "CODE_EXECUTION"
    NETWORK_ACCESS = "NETWORK_ACCESS"
    EXTERNAL_DATA_TRANSFER = "EXTERNAL_DATA_TRANSFER"
    INTEGRATION_READ = "INTEGRATION_READ"
    INTEGRATION_WRITE = "INTEGRATION_WRITE"
    EXTERNAL_TOOLS = "EXTERNAL_TOOLS"


MODES = ("off", "ask", "allow")


@dataclass(frozen=True)
class ScopeInfo:
    default: str
    modes: tuple[str, ...]
    description: dict[str, str]


SCOPES: dict[Scope, ScopeInfo] = {
    Scope.FILE_READ: ScopeInfo("allow", MODES, {
        "en": "Read, search and index files inside authorized folders",
        "de": "Dateien in freigegebenen Ordnern lesen, durchsuchen und indexieren",
        "ar": "قراءة الملفات والبحث فيها وفهرستها داخل المجلدات المصرّح بها"}),
    Scope.FILE_WRITE: ScopeInfo("ask", MODES, {
        "en": "Create, copy, move and rename files in read-write folders (overwrites always ask)",
        "de": "Dateien in beschreibbaren Ordnern erstellen, kopieren, verschieben, umbenennen (Überschreiben fragt immer)",
        "ar": "إنشاء الملفات ونسخها ونقلها وإعادة تسميتها في مجلدات القراءة والكتابة (الاستبدال يطلب الإذن دائمًا)"}),
    Scope.FILE_DELETE: ScopeInfo("ask", ("off", "ask"), {
        "en": "Move files to the recycle bin (always asks)",
        "de": "Dateien in den Papierkorb verschieben (fragt immer)",
        "ar": "نقل الملفات إلى سلة المحذوفات (يطلب الإذن دائمًا)"}),
    Scope.APP_LAUNCH: ScopeInfo("ask", MODES, {
        "en": "Start allowlisted applications and open authorized files",
        "de": "Freigegebene Programme starten und freigegebene Dateien öffnen",
        "ar": "تشغيل التطبيقات المسموح بها وفتح الملفات المصرّح بها"}),
    Scope.DESKTOP_CONTROL: ScopeInfo("off", ("off", "ask"), {
        "en": "Switch, resize and operate windows; mouse and keyboard (always asks)",
        "de": "Fenster wechseln, anordnen und bedienen; Maus und Tastatur (fragt immer)",
        "ar": "التبديل بين النوافذ وتشغيلها؛ الفأرة ولوحة المفاتيح (يطلب الإذن دائمًا)"}),
    Scope.SCREEN_CAPTURE: ScopeInfo("ask", MODES, {
        "en": "Take a screenshot of the screen, a window or a region",
        "de": "Bildschirmfoto vom Bildschirm, einem Fenster oder Bereich aufnehmen",
        "ar": "التقاط صورة للشاشة أو نافذة أو منطقة"}),
    Scope.BROWSER_READ: ScopeInfo("allow", MODES, {
        "en": "Open and read public web pages in JARVIS's own browser profile",
        "de": "Öffentliche Webseiten im eigenen Browserprofil von JARVIS öffnen und lesen",
        "ar": "فتح صفحات الويب العامة وقراءتها في ملف المتصفح الخاص بـ JARVIS"}),
    Scope.BROWSER_WRITE: ScopeInfo("ask", ("off", "ask"), {
        "en": "Type into web forms and click; submitting always asks",
        "de": "In Webformulare tippen und klicken; Absenden fragt immer",
        "ar": "الكتابة في نماذج الويب والنقر؛ الإرسال يطلب الإذن دائمًا"}),
    Scope.CODE_EXECUTION: ScopeInfo("ask", ("off", "ask"), {
        "en": "Run approved test commands in an isolated copy (always asks)",
        "de": "Freigegebene Testbefehle in einer isolierten Kopie ausführen (fragt immer)",
        "ar": "تشغيل أوامر الاختبار المعتمدة في نسخة معزولة (يطلب الإذن دائمًا)"}),
    Scope.NETWORK_ACCESS: ScopeInfo("allow", MODES, {
        "en": "Contact the internet (search service, public pages)",
        "de": "Internet kontaktieren (Suchdienst, öffentliche Seiten)",
        "ar": "الاتصال بالإنترنت (خدمة البحث والصفحات العامة)"}),
    Scope.EXTERNAL_DATA_TRANSFER: ScopeInfo("ask", ("off", "ask"), {
        "en": "Send private content (screenshots, document text) to a cloud AI (always asks)",
        "de": "Private Inhalte (Bildschirmfotos, Dokumenttext) an eine Cloud-KI senden (fragt immer)",
        "ar": "إرسال محتوى خاص (لقطات الشاشة، نصوص المستندات) إلى ذكاء اصطناعي سحابي (يطلب الإذن دائمًا)"}),
    # 0.7.0
    Scope.INTEGRATION_READ: ScopeInfo("ask", MODES, {
        "en": "Read from connected services you switched on (mail, calendar, files, GitHub, APIs)",
        "de": "Aus verbundenen, eingeschalteten Diensten lesen (E-Mail, Kalender, Dateien, GitHub, APIs)",
        "ar": "القراءة من الخدمات المتصلة التي فعّلتها (البريد، التقويم، الملفات، GitHub، واجهات API)"}),
    Scope.INTEGRATION_WRITE: ScopeInfo("ask", ("off", "ask"), {
        "en": "Send, create or change things in connected services (always asks, with a preview)",
        "de": "In verbundenen Diensten senden, erstellen oder ändern (fragt immer, mit Vorschau)",
        "ar": "الإرسال أو الإنشاء أو التعديل في الخدمات المتصلة (يطلب الإذن دائمًا مع معاينة)"}),
    Scope.EXTERNAL_TOOLS: ScopeInfo("ask", MODES, {
        "en": "Use tools of MCP servers and plugins you installed and switched on (changes always ask)",
        "de": "Werkzeuge installierter, eingeschalteter MCP-Server und Plugins nutzen (Änderungen fragen immer)",
        "ar": "استخدام أدوات خوادم MCP والإضافات المثبتة والمفعّلة (التغييرات تطلب الإذن دائمًا)"}),
}

_RANK = {"allow": 0, "ask": 1, "off": 2}


def strictest(modes: list[str]) -> str:
    return max(modes, key=lambda m: _RANK[m]) if modes else "allow"


class ScopeStore:
    def __init__(self, db: Database, clock: Clock) -> None:
        self._db = db
        self._clock = clock

    def modes(self) -> dict[str, str]:
        result = {scope.value: info.default for scope, info in SCOPES.items()}
        with self._db.read() as conn:
            for row in conn.execute("SELECT scope, mode FROM permission_scopes"):
                scope = row["scope"]
                if scope in result and row["mode"] in SCOPES[Scope(scope)].modes:
                    result[scope] = row["mode"]
        return result

    def set(self, scope: str, mode: str) -> dict[str, str]:
        try:
            info = SCOPES[Scope(scope)]
        except ValueError:
            raise KeyError(scope) from None
        if mode not in info.modes:
            raise ValueError(mode)
        with self._db.transaction() as conn:
            conn.execute(
                "INSERT INTO permission_scopes (scope, mode, updated_at) VALUES (?, ?, ?)"
                " ON CONFLICT(scope) DO UPDATE SET mode = excluded.mode, updated_at = excluded.updated_at",
                (scope, mode, iso(self._clock())),
            )
        return self.modes()

    def public(self, lang: str = "en") -> list[dict[str, object]]:
        modes = self.modes()
        return [
            {"scope": scope.value, "mode": modes[scope.value], "default": info.default, "modes": list(info.modes),
             "description": info.description.get(lang, info.description["en"])}
            for scope, info in SCOPES.items()
        ]


def scope_decision(required: set[str], modes: Mapping[str, str] | None) -> tuple[str, str | None]:
    """('allow'|'ask'|'off', the scope responsible). Unknown scopes are treated as 'off'."""
    if not required:
        return "allow", None
    worst, culprit = "allow", None
    for scope in sorted(required):
        if modes is None:
            mode = SCOPES[Scope(scope)].default if scope in Scope.__members__ else "off"
        else:
            mode = modes.get(scope, "off")
        if _RANK[mode] > _RANK[worst]:
            worst, culprit = mode, scope
    return worst, culprit


class ToolPermissionStore:
    """0.4: per-tool overrides set by the owner. They can only tighten: 'ask' (always confirm) or 'off' (never)."""

    MODES = ("ask", "off")

    def __init__(self, db: Database, clock: Clock) -> None:
        self._db = db
        self._clock = clock

    def modes(self) -> dict[str, str]:
        with self._db.read() as conn:
            return {r["tool"]: r["mode"] for r in conn.execute("SELECT tool, mode FROM tool_permissions")
                    if r["mode"] in self.MODES}

    def set(self, tool: str, mode: str) -> dict[str, str]:
        """mode: 'inherit' removes the override."""
        with self._db.transaction() as conn:
            if mode == "inherit":
                conn.execute("DELETE FROM tool_permissions WHERE tool = ?", (tool,))
            elif mode in self.MODES:
                conn.execute("INSERT INTO tool_permissions (tool, mode, updated_at) VALUES (?, ?, ?) ON CONFLICT(tool)"
                             " DO UPDATE SET mode = excluded.mode, updated_at = excluded.updated_at",
                             (tool, mode, iso(self._clock())))
            else:
                raise ValueError(mode)
        return self.modes()
