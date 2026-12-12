"""Diagnostics (0.5):  python -m app.diagnose [--zip]   (diagnose.ps1, or Settings > "Diagnostic report" in the UI)

Collects what is needed to troubleshoot an installation and exports ONE sanitized file:
data/diagnostics-<time>.zip with report.json (machine-readable), summary.txt (readable, with problems and fixes)
and log-tail.txt (last lines of the newest log, sanitized).

What is in it: versions, Windows/Python/hardware facts, configuration *without values that could identify you*,
database health and counts, optional components, provider reachability, recent error *codes*, interrupted
operations, measured startup facts.

What is never in it: API keys/tokens (only "set"/"not set"), your user name, computer name or home path, paths or
names of your authorized folders (replaced by <FOLDER-1> ...), document names or contents, chat messages,
memories, e-mail addresses, IP addresses other than localhost. Everything passes a sanitizer that replaces those
patterns and every configured secret; a test plants such data and proves none of it leaves.
Nothing is uploaded - send the file yourself if you want help.
"""

from __future__ import annotations

import getpass
import importlib.util
import io
import json
import os
import platform
import re
import shutil
import socket
import sqlite3
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
SAFE_SETTINGS = (
    "profile", "provider", "gemini_model", "openai_model", "ollama_model", "gemini_tier", "allow_paid_usage",
    "daily_cost_limit_usd", "timezone", "port", "router", "max_tool_rounds", "max_actions_per_run",
    "run_max_rounds", "run_max_provider_calls", "request_deadline_s", "ocr_engine", "ocr_languages",
    "desktop_backend", "search_provider", "browser_channel", "code_execution", "embeddings", "watch_interval_s",
    "stt_engine", "feature_desktop", "feature_browser", "feature_web", "feature_voice", "feature_screen",
    "isolate_parsing", "isolated_memory_mb", "isolated_idle_s", "ollama_num_ctx", "ollama_keep_alive",
    "cancel_grace_s",
)
PACKAGES = ("fastapi", "uvicorn", "pydantic", "pydantic_settings", "pypdf", "docx", "openpyxl", "pptx", "PIL",
            "fpdf", "psutil", "send2trash", "playwright", "pywinauto", "comtypes", "pycaw", "fastembed",
            "onnxruntime", "faster_whisper", "winrt")


# ---------------------------------------------------------------------- sanitizer
class Sanitizer:
    """Replaces identifying values by placeholders. Order matters: longest/most specific first."""

    EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
    IPV4 = re.compile(r"\b(?!127\.0\.0\.1\b)(?:\d{1,3}\.){3}\d{1,3}\b")
    KEYLIKE = re.compile(r"\b(?:AIza[0-9A-Za-z_\-]{20,}|sk-[0-9A-Za-z_\-]{16,}|[A-Za-z0-9_\-]{32,})\b")

    def __init__(self, *, secrets: list[str], folders: list[str], extra: list[str] | None = None) -> None:
        self.pairs: list[tuple[str, str]] = []
        for i, path in enumerate(sorted({p for p in folders if p}, key=len, reverse=True), 1):
            self._add(path, f"<FOLDER-{i}>")
            self._add(path.replace("\\", "/"), f"<FOLDER-{i}>")
        home = str(Path.home())
        self._add(home, "<HOME>")
        self._add(home.replace("\\", "/"), "<HOME>")
        for value, label in ((_safe(getpass.getuser), "<USER>"), (_safe(socket.gethostname), "<COMPUTER>"),
                             (os.environ.get("USERDOMAIN"), "<DOMAIN>"), (os.environ.get("COMPUTERNAME"), "<COMPUTER>")):
            if value and len(value) >= 3:
                self._add(value, label)
        try:  # 0.7.0: connector secrets this process has handled (tokens, API keys, flow URLs)
            from .integrations.credentials import known_secrets

            secrets = list(secrets) + known_secrets()
        except Exception:  # noqa: BLE001 - diagnostics must work even if the package is broken
            pass
        for secret in secrets:
            if secret and len(secret) >= 6:
                self._add(secret, "[REDACTED]")
        for value in extra or []:
            if value and len(value) >= 3:
                self._add(value, "<PRIVATE>")

    def _add(self, value: str, label: str) -> None:
        if value and (value, label) not in self.pairs:
            self.pairs.append((value, label))
            self.pairs.sort(key=lambda p: len(p[0]), reverse=True)

    def text(self, value: str) -> str:
        for needle, label in self.pairs:
            value = re.sub(re.escape(needle), label, value, flags=re.IGNORECASE)
        value = self.EMAIL.sub("<EMAIL>", value)
        value = self.IPV4.sub("<IP>", value)
        value = self.KEYLIKE.sub("[REDACTED]", value)
        from .untrusted import redact_secrets

        return str(redact_secrets(value))

    def data(self, value: Any) -> Any:
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, dict):
            return {self.text(str(k)): self.data(v) for k, v in value.items()}
        if isinstance(value, (list, tuple)):
            return [self.data(v) for v in value]
        return value


def _safe(fn: Any) -> str | None:
    try:
        return str(fn())
    except Exception:  # noqa: BLE001
        return None


# ---------------------------------------------------------------------- collection
def _module(name: str) -> str:
    try:
        if importlib.util.find_spec(name) is None:
            return "not installed"
    except (ImportError, ValueError):
        return "not installed"
    try:
        from importlib.metadata import version

        dist = {"docx": "python-docx", "pptx": "python-pptx", "PIL": "pillow", "fpdf": "fpdf2",
                "send2trash": "Send2Trash", "faster_whisper": "faster-whisper"}.get(name, name)
        return version(dist)
    except Exception:  # noqa: BLE001
        return "installed"


def _port_open(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def _windows() -> dict[str, Any]:
    if sys.platform != "win32":
        return {"applicable": False}
    info: dict[str, Any] = {"applicable": True, "version": platform.version(), "release": platform.release(),
                            "edition": _safe(platform.win32_edition)}
    try:  # pragma: no cover - Windows only
        import winreg

        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\FileSystem") as key:
            info["long_paths_enabled"] = bool(winreg.QueryValueEx(key, "LongPathsEnabled")[0])
    except OSError:
        info["long_paths_enabled"] = None
    info["windows_sandbox_installed"] = os.path.isfile(os.path.expandvars(r"%WINDIR%\System32\WindowsSandbox.exe"))
    edge = [p for p in (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe") if os.path.isfile(p)]
    info["edge_installed"] = bool(edge)
    info["powershell"] = shutil.which("powershell") is not None
    info["ui_automation_importable"] = importlib.util.find_spec("pywinauto") is not None
    info["proxy_configured_in_environment"] = any(os.environ.get(k) for k in ("HTTP_PROXY", "HTTPS_PROXY",
                                                                             "http_proxy", "https_proxy"))
    return info


def _hardware() -> dict[str, Any]:
    info: dict[str, Any] = {"cpu_logical": os.cpu_count(), "machine": platform.machine(),
                            "processor": platform.processor() or None, "python_bits": 64 if sys.maxsize > 2**32 else 32}
    try:
        import psutil

        mem = psutil.virtual_memory()
        info.update(cpu_physical=psutil.cpu_count(logical=False), ram_total_gb=round(mem.total / 1e9, 1),
                    ram_available_gb=round(mem.available / 1e9, 1))
    except Exception:  # noqa: BLE001
        pass
    return info


def collect(settings: Any = None) -> dict[str, Any]:
    from . import __version__
    from .config import Settings

    report: dict[str, Any] = {"generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                              "jarvis": __version__}
    report["system"] = {"python": sys.version.split()[0], "platform": platform.platform(),
                        "executable_in_venv": sys.prefix != sys.base_prefix, "cwd_is_project": Path.cwd() == ROOT}
    report["windows"] = _windows()
    report["hardware"] = _hardware()
    try:
        settings = settings or Settings()
        report["settings"] = {k: getattr(settings, k, None) for k in SAFE_SETTINGS}
        report["settings"]["gemini_api_key"] = "set" if settings.api_key("gemini") else "not set"
        report["settings"]["openai_api_key"] = "set" if settings.api_key("openai") else "not set"
        report["settings"]["web_contact"] = "set" if getattr(settings, "web_contact", None) else "not set"
        report["settings"]["ollama_url"] = ("local" if str(settings.ollama_url).startswith(("http://127.0.0.1",
                                                                                         "http://localhost"))
                                            else "remote (address withheld)")
        report["settings"]["web_domain_rules"] = {"allowed": len(_split(settings.web_allowed_domains)),
                                                  "blocked": len(_split(settings.web_blocked_domains))}
        report["settings_error"] = None
    except Exception as exc:  # noqa: BLE001 - an invalid .env is a common problem: report it, not its values
        report["settings"] = {}
        report["settings_error"] = f"{type(exc).__name__}: {str(exc).splitlines()[0][:300]}"
        settings = None
    report["files"] = {".env": (ROOT / ".env").exists(), ".venv": (ROOT / ".venv").exists(),
                       "constraints.txt": (ROOT / "constraints.txt").exists(),
                       ".setup-done": False}
    if settings is not None:
        db_path = settings.resolved_db_path
        report["files"][".setup-done"] = (settings.resolved_data_dir / ".setup-done").exists()
        report["database"] = _database(db_path)
        report["server"] = {"port": settings.port, "listening": _port_open(settings.port)}
        try:
            usage = shutil.disk_usage(settings.resolved_data_dir if settings.resolved_data_dir.exists() else ROOT)
            report["disk"] = {"free_gb": round(usage.free / 1e9, 1), "total_gb": round(usage.total / 1e9, 1)}
        except OSError:
            report["disk"] = None
        try:
            from .files.ocr import ocr_status

            report["ocr"] = ocr_status(settings)
        except Exception as exc:  # noqa: BLE001
            report["ocr"] = {"error": type(exc).__name__}
        report["ollama"] = _ollama(settings)
    report["packages"] = {name: _module(name) for name in PACKAGES}
    return report


def _split(value: Any) -> list[str]:
    return [v for v in str(value or "").split(",") if v.strip()]


def _ollama(settings: Any) -> dict[str, Any]:
    url = str(settings.ollama_url)
    if not url.startswith(("http://127.0.0.1", "http://localhost")):
        return {"checked": False, "reason": "remote server: not contacted by diagnostics"}
    import urllib.request

    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(url.rstrip("/") + "/api/tags", timeout=2) as resp:  # noqa: S310 - loopback only
            data = json.loads(resp.read() or b"{}")
        models = [m.get("name") for m in data.get("models", []) if isinstance(m, dict)]
        return {"checked": True, "reachable": True, "models": models[:20],
                "configured_model_present": settings.ollama_model in models
                or f"{settings.ollama_model}:latest" in models}
    except Exception as exc:  # noqa: BLE001
        return {"checked": True, "reachable": False, "error": type(exc).__name__}


def _database(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {"exists": False}
    info: dict[str, Any] = {"exists": True, "size_mb": round(path.stat().st_size / 1e6, 2)}
    wal = path.with_name(path.name + "-wal")
    info["wal_mb"] = round(wal.stat().st_size / 1e6, 2) if wal.exists() else 0
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=3)
        conn.row_factory = sqlite3.Row
        info["schema_version"] = conn.execute("PRAGMA user_version").fetchone()[0]
        info["quick_check"] = conn.execute("PRAGMA quick_check").fetchone()[0]
        for table in ("runs", "documents", "authorized_folders", "memories", "tasks", "notes", "pending_actions",
                      "operations"):
            try:
                info[f"{table}_count"] = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            except sqlite3.Error:
                info[f"{table}_count"] = None
        queries = {
            "runs_by_state": "SELECT state AS k, COUNT(*) AS n FROM runs GROUP BY state",
            "runs_by_outcome": "SELECT COALESCE(outcome, 'not assessed') AS k, COUNT(*) AS n FROM runs GROUP BY 1",
            "documents_by_status": "SELECT status AS k, COUNT(*) AS n FROM documents GROUP BY status",
            "document_errors": "SELECT error AS k, COUNT(*) AS n FROM documents WHERE error IS NOT NULL GROUP BY error",
            "operations_by_outcome": "SELECT status || ':' || COALESCE(outcome, '-') AS k, COUNT(*) AS n FROM"
                                     " operations GROUP BY 1",
            "folders_by_access": "SELECT access || CASE WHEN trusted_code = 1 THEN '+trusted_code' ELSE '' END AS k,"
                                 " COUNT(*) AS n FROM authorized_folders GROUP BY 1",
            # 0.5.1: uncertain effects nothing has settled yet (they make JARVIS ask before touching the same
            # files/desktop again) and how the others were settled - counts only, no paths
            "uncertain_open": "SELECT tool AS k, COUNT(*) AS n FROM operations WHERE outcome IN ('partial', 'unknown')"
                              " AND mutating = 1 AND resolved_by IS NULL GROUP BY tool",
            "uncertain_settled": "SELECT CASE WHEN resolved_by = 'reconciled' THEN 'reconciled' ELSE 'owner_approved'"
                                 " END AS k, COUNT(*) AS n FROM operations WHERE resolved_by IS NOT NULL GROUP BY 1",
        }
        for name, sql in queries.items():
            try:
                info[name] = {str(r["k"]): r["n"] for r in conn.execute(sql)}
            except sqlite3.Error:
                info[name] = None
        try:
            info["recent_errors"] = [dict(r) for r in conn.execute(
                "SELECT timestamp, event_type, tool, error_code FROM audit_events WHERE status IN ('error', 'denied',"
                " 'refused') ORDER BY id DESC LIMIT 30")]
        except sqlite3.Error:
            info["recent_errors"] = None
        conn.close()
    except sqlite3.Error as exc:
        info["error"] = type(exc).__name__
    return info


def _private_values(settings: Any) -> tuple[list[str], list[str]]:
    """Folder paths and other private strings from the database (only to remove them from the report)."""
    folders: list[str] = []
    extra: list[str] = []
    if settings is None:
        return folders, extra
    try:
        conn = sqlite3.connect(f"file:{settings.resolved_db_path}?mode=ro", uri=True, timeout=3)
        folders = [r[0] for r in conn.execute("SELECT path FROM authorized_folders")]
        extra = [r[0] for r in conn.execute("SELECT label FROM authorized_folders")]
        extra += [r[0] for r in conn.execute("SELECT name FROM documents LIMIT 20000")]
        conn.close()
    except sqlite3.Error:
        pass
    folders.append(str(settings.resolved_data_dir))
    return folders, [e for e in extra if e and e not in ("uploads", "jarvis-output")]


def _log_tail(settings: Any, lines: int = 80) -> str:
    if settings is None:
        return ""
    logs = sorted((settings.resolved_data_dir / "logs").glob("jarvis-*.log"), key=lambda p: p.stat().st_mtime) \
        if (settings.resolved_data_dir / "logs").is_dir() else []
    if not logs:
        return "(no log files in data/logs - start.ps1 writes them)"
    newest = [p for p in logs if p.name.endswith(".err.log")][-1:] or logs[-1:]
    text = newest[0].read_text("utf-8", errors="replace").splitlines()[-lines:]
    return f"{newest[0].name} (last {len(text)} lines)\n" + "\n".join(text)


PROBLEM_HINTS = (
    (lambda r: bool(r.get("settings_error")), "Configuration problem in .env: {settings_error} - run configure.ps1"),
    (lambda r: (r.get("database") or {}).get("quick_check") not in (None, "ok"),
     "Database check failed - restore a backup (docs/RUNBOOK.md)"),
    (lambda r: not r["files"][".venv"], "No .venv - run install.ps1"),
    (lambda r: (r.get("ollama") or {}).get("checked") and (r.get("settings") or {}).get("provider") == "ollama"
     and not (r.get("ollama") or {}).get("reachable"), "Ollama is selected but not reachable - start Ollama"),
    (lambda r: (r.get("settings") or {}).get("provider") == "gemini"
     and (r.get("settings") or {}).get("gemini_api_key") == "not set", "Gemini is selected but no API key is set"),
    (lambda r: (r.get("disk") or {}).get("free_gb", 99) < 2, "Less than 2 GB free disk space"),
    (lambda r: ((r.get("database") or {}).get("operations_by_outcome") or {}).get("interrupted:unknown"),
     "Some actions were interrupted with an unknown outcome - check the tasks marked 'uncertain'"),
    (lambda r: sum(((r.get("database") or {}).get("uncertain_open") or {}).values()),
     "Some interrupted actions are still unsettled: JARVIS asks before changing the same files or using the "
     "desktop again - check the result, then approve or reject"),
)


def problems(report: dict[str, Any]) -> list[str]:
    found = []
    for test, hint in PROBLEM_HINTS:
        try:
            if test(report):
                found.append(hint.format(**report))
        except Exception:  # noqa: BLE001
            continue
    return found


def render(report: dict[str, Any], secrets: tuple[str, ...] = ()) -> str:
    """Readable text (0.4 API, kept): redacted JSON of the report."""
    sanitizer = Sanitizer(secrets=list(secrets), folders=[])
    return "JARVIS diagnostics (no API keys; share only if you want help)\n" + sanitizer.text(
        json.dumps(report, indent=2, ensure_ascii=False, default=str))


def export(settings: Any = None, out_dir: Path | None = None) -> tuple[Path, dict[str, Any]]:
    """Write the sanitized diagnostics zip; returns (path, sanitized report)."""
    from .config import Settings

    try:
        settings = settings or Settings()
    except Exception:  # noqa: BLE001
        settings = None
    report = collect(settings)
    report["problems"] = problems(report)
    secrets = [k for k in ((settings.api_key("gemini"), settings.api_key("openai")) if settings else ()) if k]
    secrets += [v for k, v in os.environ.items() if any(t in k.upper() for t in ("KEY", "TOKEN", "SECRET", "PASSWORD"))
                and v and len(v) >= 8]
    folders, extra = _private_values(settings)
    sanitizer = Sanitizer(secrets=secrets, folders=folders, extra=extra)
    clean = sanitizer.data(report)
    summary = [f"JARVIS {clean.get('jarvis')} diagnostics - {clean.get('generated_at')}",
               "Nothing personal is included: no keys, user/computer names, folder paths, document names or contents.",
               "", "Problems found:" if clean["problems"] else "No problems found."]
    summary += [f"  - {p}" for p in clean["problems"]]
    db = clean.get("database") or {}
    summary += ["", f"Profile: {(clean.get('settings') or {}).get('profile')}  Provider: "
                f"{(clean.get('settings') or {}).get('provider')}  Schema: {db.get('schema_version')}  "
                f"DB check: {db.get('quick_check')}",
                f"Hardware: {clean['hardware']}"]
    out_dir = out_dir or (settings.resolved_data_dir if settings else ROOT / "data")
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"diagnostics-{datetime.now():%Y%m%d-%H%M%S}.zip"
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("report.json", json.dumps(clean, indent=2, ensure_ascii=False, default=str))
        zf.writestr("summary.txt", "\n".join(summary) + "\n")
        zf.writestr("log-tail.txt", sanitizer.text(_log_tail(settings)) + "\n")
    path.write_bytes(buffer.getvalue())
    return path, clean


def main() -> int:
    path, clean = export()
    print(json.dumps({k: clean[k] for k in ("jarvis", "system", "hardware", "problems")}, indent=2,
                     ensure_ascii=False, default=str))
    print(f"\nSaved (sanitized): {path}")
    for line in clean["problems"]:
        print("PROBLEM:", line)
    return 1 if clean["problems"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
