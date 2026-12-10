"""Diagnostics report (0.4):  python -m app.diagnose   (or diagnose.ps1)

Collects what is needed to troubleshoot an installation - versions, configuration WITHOUT secrets, database
health, optional components, recent error codes - and writes data/diagnostics-<time>.txt. API keys are reported
only as "set"/"not set"; the whole report is passed through the secret redaction as a second line of defence.
Nothing is uploaded; send the file yourself if you want help.
"""

from __future__ import annotations

import importlib.util
import json
import os
import platform
import socket
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
SAFE_SETTINGS = (
    "provider", "gemini_model", "openai_model", "ollama_url", "ollama_model", "gemini_tier", "allow_paid_usage",
    "daily_cost_limit_usd", "timezone", "port", "router", "max_tool_rounds", "max_actions_per_run",
    "run_max_rounds", "run_max_provider_calls", "request_deadline_s", "ocr_engine", "ocr_languages",
    "desktop_backend", "search_provider", "web_allowed_domains", "web_blocked_domains", "browser_channel",
    "code_execution", "code_require_network_isolation", "embeddings", "watch_interval_s", "stt_engine",
)


def _module(name: str) -> str:
    spec = importlib.util.find_spec(name)
    if spec is None:
        return "not installed"
    try:
        from importlib.metadata import version

        return version(name)
    except Exception:  # noqa: BLE001
        return "installed"


def _port_open(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def collect(settings: Any = None) -> dict[str, Any]:
    from . import __version__
    from .config import Settings

    report: dict[str, Any] = {"generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                              "jarvis": __version__}
    report["system"] = {"python": sys.version.split()[0], "platform": platform.platform(),
                        "executable_in_venv": sys.prefix != sys.base_prefix, "cwd_is_project": Path.cwd() == ROOT}
    try:
        settings = settings or Settings()
        report["settings"] = {k: getattr(settings, k, None) for k in SAFE_SETTINGS}
        report["settings"]["gemini_api_key"] = "set" if settings.api_key("gemini") else "not set"
        report["settings"]["openai_api_key"] = "set" if settings.api_key("openai") else "not set"
        report["settings"]["web_contact"] = "set" if getattr(settings, "web_contact", None) else "not set"
        report["settings_error"] = None
    except Exception as exc:  # noqa: BLE001 - an invalid .env is a common problem: report it, not its values
        report["settings"] = {}
        report["settings_error"] = f"{type(exc).__name__}: {str(exc).splitlines()[0][:300]}"
        settings = None
    report["files"] = {".env": (ROOT / ".env").exists(), ".venv": (ROOT / ".venv").exists(),
                       "constraints.txt": (ROOT / "constraints.txt").exists()}
    if settings is not None:
        db_path = settings.resolved_db_path
        report["database"] = _database(db_path)
        report["server"] = {"port": settings.port, "listening": _port_open(settings.port)}
        try:
            from .files.ocr import ocr_status

            report["ocr"] = ocr_status(settings)
        except Exception as exc:  # noqa: BLE001
            report["ocr"] = {"error": type(exc).__name__}
    report["packages"] = {name: _module(name) for name in (
        "fastapi", "uvicorn", "pydantic", "pypdf", "docx", "openpyxl", "pptx", "PIL", "fpdf", "psutil", "send2trash",
        "playwright", "pywinauto", "pycaw", "fastembed", "faster_whisper", "winrt")}
    edge = [p for p in (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe") if os.path.isfile(p)]
    report["browser"] = {"edge": edge[0] if edge else None}
    return report


def _database(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {"exists": False, "path": str(path)}
    info: dict[str, Any] = {"exists": True, "size_mb": round(path.stat().st_size / 1e6, 2)}
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=3)
        conn.row_factory = sqlite3.Row
        info["schema_version"] = conn.execute("PRAGMA user_version").fetchone()[0]
        info["quick_check"] = conn.execute("PRAGMA quick_check").fetchone()[0]
        for table in ("runs", "documents", "authorized_folders", "memories", "tasks", "pending_actions"):
            try:
                info[f"{table}_count"] = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            except sqlite3.Error:
                info[f"{table}_count"] = None
        try:
            info["runs_by_state"] = {r["state"]: r["n"] for r in conn.execute(
                "SELECT state, COUNT(*) AS n FROM runs GROUP BY state")}
            info["recent_errors"] = [dict(r) for r in conn.execute(
                "SELECT timestamp, event_type, tool, error_code FROM audit_events WHERE status IN ('error', 'denied',"
                " 'refused') ORDER BY id DESC LIMIT 20")]
        except sqlite3.Error:
            pass
        conn.close()
    except sqlite3.Error as exc:
        info["error"] = type(exc).__name__
    return info


def render(report: dict[str, Any], secrets: tuple[str, ...] = ()) -> str:
    from .untrusted import redact_secrets

    text = "JARVIS diagnostics (no API keys; share only if you want help)\n" + json.dumps(
        report, indent=2, ensure_ascii=False, default=str)
    text = str(redact_secrets(text))
    for secret in secrets:  # belt and braces: the exact configured keys can never appear
        if secret and len(secret) >= 8:
            text = text.replace(secret, "[REDACTED]")
    return text


def main() -> int:
    report = collect()
    secrets: tuple[str, ...] = ()
    try:
        from .config import Settings

        cfg = Settings()
        secrets = tuple(k for k in (cfg.api_key("gemini"), cfg.api_key("openai")) if k)
    except Exception:  # noqa: BLE001
        pass
    text = render(report, secrets)
    out_dir = ROOT / "data"
    try:
        from .config import Settings

        out_dir = Settings().resolved_data_dir
    except Exception:  # noqa: BLE001
        pass
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"diagnostics-{datetime.now():%Y%m%d-%H%M%S}.txt"
    path.write_text(text + "\n", encoding="utf-8")
    print(text)
    print(f"\nSaved: {path}")
    problems = []
    if report.get("settings_error"):
        problems.append(f".env/configuration problem: {report['settings_error']}")
    db = report.get("database") or {}
    if db.get("quick_check") not in (None, "ok"):
        problems.append("database check failed - restore a backup (docs/RUNBOOK.md)")
    if not report["files"][".venv"]:
        problems.append("no .venv - run install.ps1")
    for line in problems:
        print("PROBLEM:", line)
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
