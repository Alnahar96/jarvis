"""0.6.1: structured crash reports with automatic secret redaction.

Every unhandled exception - in the server process, in any thread, or in an HTTP handler - is written to
data/crash/crash-<time>-<id>.json: exception type, redacted message, traceback frames with paths relative to the
JARVIS folder (so VS Code can jump to `app/x.py:123`), versions, platform, operating mode and a redacted log tail.
A hard crash (segfault, DLL failure) is caught by `faulthandler` into data/crash/fault.log.

Redaction: configured API keys and anything key-like, e-mail addresses, IP addresses, the user name, computer
name and home path, authorized folder paths (diagnose.Sanitizer). Exception messages can contain user data, so
they pass the same sanitizer. Nothing is uploaded. At most KEEP reports are kept.
"""

from __future__ import annotations

import faulthandler
import json
import os
import platform
import sys
import threading
import traceback
import uuid
from datetime import datetime, timezone
from pathlib import Path
from types import TracebackType
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
KEEP = 20
_installed: dict[str, Any] = {}


def crash_dir(settings: Any = None) -> Path:
    base = settings.resolved_data_dir if settings is not None else ROOT / "data"
    return base / "crash"


def _sanitizer(settings: Any) -> Any:
    from .diagnose import Sanitizer, _private_values

    secrets: list[str] = []
    if settings is not None:
        for name in ("gemini", "openai"):
            try:
                key = settings.api_key(name)
            except Exception:  # noqa: BLE001
                key = None
            if key:
                secrets.append(key)
    secrets += [v for k, v in os.environ.items()
                if any(t in k.upper() for t in ("KEY", "TOKEN", "SECRET", "PASSWORD")) and v and len(v) >= 8]
    try:
        folders, extra = _private_values(settings)
    except Exception:  # noqa: BLE001
        folders, extra = [], []
    sanitizer = Sanitizer(secrets=secrets, folders=folders, extra=extra)
    sanitizer._add(str(ROOT), "<JARVIS>")
    sanitizer._add(str(ROOT).replace("\\", "/"), "<JARVIS>")
    return sanitizer


def relative(path: str) -> str:
    """Paths inside the JARVIS folder become `app/x.py`; library paths keep only `site-packages/...`."""
    try:
        return Path(path).resolve().relative_to(ROOT).as_posix()
    except (ValueError, OSError):
        norm = path.replace("\\", "/")
        for marker in ("site-packages/", "lib/python", "Lib/"):
            if marker in norm:
                return "<python>/" + norm.split(marker, 1)[1]
        return "<outside>/" + Path(path).name


def frames(tb: TracebackType | None, limit: int = 40) -> list[dict[str, Any]]:
    out = []
    for fs in traceback.extract_tb(tb, limit=limit):
        out.append({"file": relative(fs.filename), "line": fs.lineno, "function": fs.name,
                    "code": (fs.line or "")[:200]})
    return out


def build_report(exc_type: type[BaseException], exc: BaseException, tb: TracebackType | None, *, where: str,
                 settings: Any = None) -> dict[str, Any]:
    from . import __version__

    chain = []
    cause = exc.__cause__ or exc.__context__
    depth = 0
    while cause is not None and depth < 5:
        chain.append({"type": type(cause).__name__, "message": str(cause)[:2000], "frames": frames(cause.__traceback__)})
        cause = cause.__cause__ or cause.__context__
        depth += 1
    mode = None
    if settings is not None:
        mode = getattr(settings, "profile", None)
    try:
        from .diagnose import _log_tail

        tail = _log_tail(settings, 40) if settings is not None else ""
    except Exception:  # noqa: BLE001
        tail = ""
    report = {
        "id": uuid.uuid4().hex[:12],
        "time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "where": where,
        "type": exc_type.__name__,
        "module": exc_type.__module__,
        "message": str(exc)[:4000],
        "frames": frames(tb),
        "caused_by": chain,
        "jarvis": __version__,
        "python": sys.version.split()[0],
        "platform": f"{platform.system()} {platform.release()} {platform.machine()}",
        "mode": mode,
        "thread": threading.current_thread().name,
        "log_tail": tail,
        "how_to_debug": "Open the JARVIS folder in VS Code; the file:line pairs in 'frames' are relative to it.",
    }
    try:
        return _sanitizer(settings).data(report)
    except Exception:  # noqa: BLE001 - never lose the report because redaction failed: drop free text instead
        report["message"] = "[message dropped: redaction failed]"
        report["log_tail"] = ""
        for c in report["caused_by"]:
            c["message"] = "[dropped]"
        return report


def write_report(exc_type: type[BaseException], exc: BaseException, tb: TracebackType | None, *, where: str,
                 settings: Any = None) -> Path | None:
    try:
        report = build_report(exc_type, exc, tb, where=where, settings=settings)
        folder = crash_dir(settings)
        folder.mkdir(parents=True, exist_ok=True)  # effect-ok: crash reports in JARVIS's data folder
        path = folder / f"crash-{datetime.now():%Y%m%d-%H%M%S}-{report['id']}.json"
        path.write_text(json.dumps(report, indent=2, ensure_ascii=False, default=str), encoding="utf-8")  # effect-ok: crash report (JARVIS data folder)
        for old in sorted(folder.glob("crash-*.json"))[:-KEEP]:
            old.unlink(missing_ok=True)  # effect-ok: rotate old crash reports
        return path
    except Exception:  # noqa: BLE001 - crash reporting must never raise
        return None


def recent(settings: Any = None, limit: int = 5) -> list[dict[str, Any]]:
    folder = crash_dir(settings)
    out = []
    for path in sorted(folder.glob("crash-*.json"), reverse=True)[:limit] if folder.is_dir() else []:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            top = (data.get("frames") or [{}])[-1]
            out.append({"file": path.name, "time": data.get("time"), "where": data.get("where"),
                        "type": data.get("type"), "at": f"{top.get('file')}:{top.get('line')}"})
        except (OSError, ValueError):
            continue
    return out


def install(settings: Any = None) -> None:
    """Hook process-wide handlers once (idempotent; tests can call it repeatedly)."""
    if _installed.get("done"):
        _installed["settings"] = settings
        return
    _installed.update(done=True, settings=settings)
    previous_hook = sys.excepthook
    previous_thread_hook = threading.excepthook

    def hook(exc_type: type[BaseException], exc: BaseException, tb: TracebackType | None) -> None:
        if not issubclass(exc_type, KeyboardInterrupt):
            write_report(exc_type, exc, tb, where="process", settings=_installed.get("settings"))
        previous_hook(exc_type, exc, tb)

    def thread_hook(args: threading.ExceptHookArgs) -> None:
        if args.exc_type is not SystemExit and args.exc_value is not None:
            name = args.thread.name if args.thread is not None else "?"
            write_report(args.exc_type, args.exc_value, args.exc_traceback, where=f"thread:{name}",
                         settings=_installed.get("settings"))
        previous_thread_hook(args)

    sys.excepthook = hook
    threading.excepthook = thread_hook
    try:
        folder = crash_dir(settings)
        folder.mkdir(parents=True, exist_ok=True)  # effect-ok: JARVIS data folder
        handle = open(folder / "fault.log", "a", encoding="utf-8")  # noqa: SIM115 - must stay open for faulthandler; effect-ok: faulthandler log (JARVIS data)
        faulthandler.enable(file=handle, all_threads=True)
        _installed["fault_file"] = handle
    except OSError:
        pass
