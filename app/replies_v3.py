"""Readable replies for 0.3 tool results (used by the offline fake provider and approval outcomes).

Only facts present in the tool result are shown; "verified" is reported exactly as the tool returned it.
"""

from __future__ import annotations

import re
from typing import Any

_L = {
    "found": {"en": "Found {n} result(s):", "de": "{n} Treffer:", "ar": "تم العثور على {n} نتيجة:"},
    "none": {"en": "Nothing found.", "de": "Nichts gefunden.", "ar": "لم يتم العثور على شيء."},
    "summary": {"en": "Summary of {p} (local, with page numbers):", "de": "Zusammenfassung von {p} (lokal, mit Seitenzahlen):",
                "ar": "ملخص {p} (محلي، مع أرقام الصفحات):"},
    "terms": {"en": "Key terms", "de": "Schlüsselbegriffe", "ar": "المصطلحات الرئيسية"},
    "dups": {"en": "{g} duplicate group(s), {mb} MB reclaimable:", "de": "{g} Duplikat-Gruppe(n), {mb} MB einsparbar:",
             "ar": "{g} مجموعة مكررة، يمكن توفير {mb} ميغابايت:"},
    "plan": {"en": "Proposed plan ({n} operations) - nothing has been changed yet:",
             "de": "Vorgeschlagener Plan ({n} Operationen) - noch wurde nichts geändert:",
             "ar": "الخطة المقترحة ({n} عملية) - لم يتم تغيير أي شيء بعد:"},
    "ops": {"en": "Completed {c} of {p} file operation(s). Verified: {v}.", "de": "{c} von {p} Dateioperation(en) erledigt. Überprüft: {v}.",
            "ar": "تم تنفيذ {c} من {p} عملية ملفات. تم التحقق: {v}."},
    "failed_op": {"en": "Stopped at: {e}", "de": "Abgebrochen bei: {e}", "ar": "توقف عند: {e}"},
    "launched": {"en": "Started {a}. Window verified: {v}.", "de": "{a} gestartet. Fenster überprüft: {v}.",
                 "ar": "تم تشغيل {a}. تم التحقق من النافذة: {v}."},
    "project": {"en": "Project {p}: {f} files.", "de": "Projekt {p}: {f} Dateien.", "ar": "المشروع {p}: {f} ملف."},
    "system": {"en": "CPU {c} % · RAM {r} % used ({a} GB free)", "de": "CPU {c} % · RAM {r} % belegt ({a} GB frei)",
               "ar": "المعالج {c}٪ · الذاكرة {r}٪ مستخدمة ({a} غيغابايت متاحة)"},
    "screen": {"en": "Captured {t} ({w}×{h}), {r} redaction(s).", "de": "Aufgenommen: {t} ({w}×{h}), {r} Schwärzung(en).",
               "ar": "تم التقاط {t} ({w}×{h})، {r} حجب."},
    "error": {"en": "Detected error", "de": "Erkannter Fehler", "ar": "الخطأ المكتشف"},
    "sources": {"en": "Sources ({n}):", "de": "Quellen ({n}):", "ar": "المصادر ({n}):"},
    "tests": {"en": "Tests in sandbox: {s} (exit code {c}, {d} s).", "de": "Tests in der Sandbox: {s} (Exit-Code {c}, {d} s).",
              "ar": "الاختبارات في البيئة المعزولة: {s} (رمز الخروج {c}، {d} ث)."},
    "written": {"en": "Created {p} ({b} bytes). Verified: {v}.", "de": "{p} erstellt ({b} Bytes). Überprüft: {v}.",
                "ar": "تم إنشاء {p} ({b} بايت). تم التحقق: {v}."},
    "done": {"en": "{tool} finished. Verified: {v}.", "de": "{tool} abgeschlossen. Überprüft: {v}.",
             "ar": "اكتمل {tool}. تم التحقق: {v}."},
    "yes": {"en": "yes", "de": "ja", "ar": "نعم"}, "no": {"en": "no", "de": "nein", "ar": "لا"},
    "unknown": {"en": "not verifiable", "de": "nicht überprüfbar", "ar": "غير قابل للتحقق"},
    "withheld": {"en": "Content not shown: this folder is not shared with the cloud AI.",
                 "de": "Inhalt nicht angezeigt: dieser Ordner ist nicht für die Cloud-KI freigegeben.",
                 "ar": "لم يُعرض المحتوى: هذا المجلد غير مشارك مع الذكاء الاصطناعي السحابي."},
}


def _t(key: str, lang: str, **kw: Any) -> str:
    return _L[key].get(lang, _L[key]["en"]).format(**kw)


def unwrap(text: Any) -> str:
    return re.sub(r"</?data[^>]*>", "", str(text or "")).strip()


def _v(lang: str, value: Any) -> str:
    return _t("yes" if value is True else "no" if value is False else "unknown", lang)


def format_v3(lang: str, name: str, out: dict[str, Any]) -> str | None:
    if out.get("content_withheld") and name in ("read_document", "summarize_document", "compare_documents",
                                                "extract_info", "study_material"):
        return _t("withheld", lang)
    if name == "search_files":
        hits = out.get("results", [])
        if not hits:
            return _t("none", lang)
        lines = [_t("found", lang, n=len(hits))]
        for hit in hits:
            page = f" (p. {hit['page']})" if hit.get("page") else ""
            snippet = unwrap(hit.get("snippet"))[:140]
            lines.append(f"• {hit['path']}{page}" + (f" - {snippet}" if snippet else ""))
        return "\n".join(lines)
    if name in ("summarize_document", "study_material"):
        doc = out.get("document") or {}
        path = doc.get("path") if isinstance(doc, dict) else doc
        lines = [_t("summary", lang, p=path or "")]
        for item in out.get("summary", []):
            page = f" [p. {item['page']}]" if item.get("page") is not None else ""
            lines.append(f"• {unwrap(item['text'])[:300]}{page}")
        if out.get("key_terms"):
            lines.append(f"{_t('terms', lang)}: " + ", ".join(out["key_terms"][:12]))
        return "\n".join(lines)
    if name == "read_document":
        return unwrap(out.get("content"))[:1500]
    if name == "find_duplicates":
        lines = [_t("dups", lang, g=out.get("duplicate_groups", 0), mb=round(out.get("wasted_bytes", 0) / 1e6, 2))]
        for group in out.get("groups", [])[:10]:
            lines.append("• " + " = ".join(group["files"]))
        return "\n".join(lines)
    if name == "propose_organization":
        lines = [_t("plan", lang, n=out.get("count", 0))]
        for op in out.get("operations", [])[:15]:
            lines.append(f"• {op['op']}: {op.get('src') or ''} → {op.get('dst') or ''}".replace(" →  ", " "))
        return "\n".join(lines)
    if "completed" in out and "planned" in out:
        text = _t("ops", lang, c=out["completed"], p=out["planned"], v=_v(lang, out.get("verified")))
        if out.get("failed"):
            text += " " + _t("failed_op", lang, e=out["failed"]["error"])
        return text
    if name == "launch_app":
        return _t("launched", lang, a=out.get("app"), v=_v(lang, out.get("verified")))
    if name == "analyze_project":
        langs = ", ".join(f"{l['language']} ({l['files']})" for l in out.get("languages", [])[:5])
        lines = [_t("project", lang, p=out.get("path"), f=out.get("files")), langs, *out.get("tree", [])[:20]]
        return "\n".join(line for line in lines if line)
    if name == "system_status":
        mem = out.get("memory", {})
        return _t("system", lang, c=out.get("cpu_percent"), r=mem.get("used_percent"), a=mem.get("available_gb"))
    if name == "capture_screen":
        lines = [_t("screen", lang, t=out.get("target"), w=out.get("width"), h=out.get("height"), r=out.get("redactions"))]
        for err in out.get("detected_errors", [])[:3]:
            loc = err.get("location") or {}
            lines.append(f"{_t('error', lang)}: {err['type']}: {err.get('message', '')} "
                         f"({loc.get('file', '?')}:{loc.get('line', '?')}) - {err.get('hint') or ''}")
        text = unwrap(out.get("text"))
        if text and not out.get("detected_errors"):
            lines.append(text[:600])
        return "\n".join(lines)
    if name == "research_topic":
        sources = out.get("sources", [])
        lines = [_t("sources", lang, n=len(sources))]
        lines += [f"[{s['n']}] {s['title']} - {s['url']} ({s['retrieved_at']})" for s in sources]
        return "\n".join(lines)
    if name == "run_tests":
        summary = (out.get("summary") or {}).get("line") or ("passed" if out.get("passed") else "failed")
        return _t("tests", lang, s=summary, c=out.get("exit_code"), d=out.get("duration_s"))
    if name in ("generate_document", "create_report", "create_project_report", "create_research_report"):
        return _t("written", lang, p=out.get("path"), b=out.get("bytes"), v=_v(lang, out.get("verified")))
    if "verified" in out:
        return _t("done", lang, tool=name, v=_v(lang, out.get("verified")))
    return None
