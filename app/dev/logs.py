"""Error and log analysis: Python/JavaScript/Java/C# tracebacks and compiler messages -> structured findings
with locally known explanations. Works on log files, terminal output and OCR'd screen text."""

from __future__ import annotations

import re
from collections import Counter
from typing import Any

_PY_FRAME = re.compile(r'File "(?P<file>[^"]+)", line (?P<line>\d+)(?:, in (?P<func>[^\n]+))?')
_PY_EXC = re.compile(r"^(?P<type>[A-Za-z_][\w.]*(?:Error|Exception|Exit|Interrupt|Warning|Iteration))"
                     r"(?::\s*(?P<msg>.*))?$", re.MULTILINE)
_JS_EXC = re.compile(r"^(?:Uncaught\s+)?(?P<type>(?:Type|Reference|Syntax|Range|URI|Eval|Aggregate)?Error):\s*(?P<msg>.+)$",
                     re.MULTILINE)
_JS_FRAME = re.compile(r"at (?:(?P<func>[^\s(]+) )?\(?(?P<file>[^\s():]+\.[cm]?[jt]sx?):(?P<line>\d+):(?P<col>\d+)\)?")
_JAVA_EXC = re.compile(r"(?:Exception in thread \"[^\"]+\" )?(?P<type>(?:[a-z]\w*\.)+[A-Z]\w*(?:Exception|Error))"
                       r"(?::\s*(?P<msg>.*))?")
_JAVA_FRAME = re.compile(r"at (?P<func>[\w.$<>]+)\((?P<file>[\w$]+\.java):(?P<line>\d+)\)")
_COMPILER = re.compile(r"^(?P<file>[\w./\\-]+\.\w+):(?P<line>\d+)(?::(?P<col>\d+))?:\s*(?P<level>error|warning|fatal error)"
                       r"[:\s]+(?P<msg>.+)$", re.MULTILINE | re.IGNORECASE)
_LOG_LEVEL = re.compile(r"\b(CRITICAL|FATAL|ERROR|WARN(?:ING)?|INFO|DEBUG)\b")

HINTS = {
    "ZeroDivisionError": "A number is divided by zero. Check the divisor before dividing or handle the zero case.",
    "KeyError": "A dictionary key does not exist. Use dict.get(key, default) or check 'key in dict' first.",
    "IndexError": "A list/tuple index is out of range. Check the length before indexing.",
    "AttributeError": "The object has no such attribute - often a None value or a typo in the attribute name.",
    "TypeError": "An operation received a value of the wrong type (e.g. None, str instead of int, wrong argument count).",
    "ValueError": "The value has the right type but an invalid content (e.g. int('abc')).",
    "NameError": "A variable or function name is used before it is defined, or it is misspelled.",
    "ModuleNotFoundError": "The module is not installed in the active environment or the import path is wrong.",
    "ImportError": "The module exists but the imported name does not (version mismatch, circular import, typo).",
    "FileNotFoundError": "The file path does not exist relative to the current working directory.",
    "PermissionError": "The process lacks permission for the file/folder, or the file is open in another program.",
    "IndentationError": "Inconsistent indentation (mixed tabs/spaces or a missing indented block).",
    "SyntaxError": "The code cannot be parsed - check the reported line and the line before it.",
    "RecursionError": "A function calls itself without a reachable stop condition.",
    "UnicodeDecodeError": "A file is read with the wrong encoding - pass encoding='utf-8' (or the real encoding).",
    "AssertionError": "An assert statement failed: the checked condition is false at that point.",
    "ReferenceError": "A variable is used that is not declared in this scope.",
    "NullPointerException": "An object reference is null when a method/field is accessed.",
    "ArrayIndexOutOfBoundsException": "An array index is outside 0..length-1.",
    "ClassNotFoundException": "The class is not on the classpath (missing dependency or wrong package name).",
}


def _hint(exc_type: str) -> str | None:
    short = exc_type.split(".")[-1]
    if short in HINTS:
        return HINTS[short]
    if short == "TypeError" or exc_type.endswith("TypeError"):
        return HINTS["TypeError"]
    return None


def parse_errors(text: str, *, limit: int = 10) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    if "Traceback (most recent call last)" in text or _PY_FRAME.search(text):
        for block in re.split(r"(?=Traceback \(most recent call last\))", text):
            frame_matches = list(_PY_FRAME.finditer(block))
            frames = [{"file": m["file"], "line": int(m["line"]), "function": (m["func"] or "").strip()}
                      for m in frame_matches]
            tail_start = frame_matches[-1].end() if frame_matches else 0
            exc = _PY_EXC.search(block, tail_start)  # the first exception line after the last frame
            if exc or frames:
                etype = exc["type"] if exc else "UnknownError"
                findings.append({"language": "python", "type": etype, "message": (exc["msg"] or "").strip()[:300] if exc else "",
                                 "frames": frames[-8:], "location": frames[-1] if frames else None, "hint": _hint(etype)})
    for match in _JS_EXC.finditer(text):
        tail = text[match.end(): match.end() + 1500]
        frames = [{"file": m["file"], "line": int(m["line"]), "function": m["func"] or ""} for m in _JS_FRAME.finditer(tail)][:8]
        findings.append({"language": "javascript", "type": match["type"], "message": match["msg"].strip()[:300],
                         "frames": frames, "location": frames[0] if frames else None, "hint": _hint(match["type"])})
    for match in _JAVA_EXC.finditer(text):
        if any(f["type"] == match["type"] for f in findings):
            continue
        tail = text[match.end(): match.end() + 2000]
        frames = [{"file": m["file"], "line": int(m["line"]), "function": m["func"]} for m in _JAVA_FRAME.finditer(tail)][:8]
        if frames or "Exception in thread" in text:
            findings.append({"language": "java", "type": match["type"], "message": (match["msg"] or "").strip()[:300],
                             "frames": frames, "location": frames[0] if frames else None, "hint": _hint(match["type"])})
    for match in _COMPILER.finditer(text):
        findings.append({"language": "compiler", "type": match["level"].lower(), "message": match["msg"].strip()[:300],
                         "frames": [], "location": {"file": match["file"], "line": int(match["line"])}, "hint": None})
    return findings[:limit]


def analyze_log(text: str) -> dict[str, Any]:
    levels = Counter(m.group(1).upper().replace("WARNING", "WARN") for m in _LOG_LEVEL.finditer(text))
    errors = parse_errors(text, limit=20)
    error_lines = [line.strip()[:200] for line in text.splitlines() if re.search(r"\b(ERROR|CRITICAL|FATAL)\b", line)]
    common = Counter(re.sub(r"\d+", "#", line) for line in error_lines).most_common(8)
    return {"lines": text.count("\n") + 1, "levels": dict(levels), "errors": errors,
            "most_common_error_lines": [{"pattern": p, "count": c} for p, c in common],
            "first_error": error_lines[0] if error_lines else None, "last_error": error_lines[-1] if error_lines else None}
