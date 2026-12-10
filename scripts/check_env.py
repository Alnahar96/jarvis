"""Prerequisite check for JARVIS 0.1. Standard library only; read-only; no network access.

Usage (from the project folder):
    py -3.12 scripts\\check_env.py            # before creating the venv
    .venv\\Scripts\\python scripts\\check_env.py  # after installing
"""

from __future__ import annotations

import importlib.util
import os
import platform
import shutil
import socket
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
results: list[tuple[str, str, str]] = []


def report(status: str, name: str, detail: str) -> None:
    results.append((status, name, detail))


def check_python() -> None:
    v = sys.version_info
    detail = f"{platform.python_implementation()} {v.major}.{v.minor}.{v.micro} at {sys.executable}"
    if (v.major, v.minor) < (3, 12):
        report("FAIL", "Python >= 3.12", detail + " -> install Python 3.12 from python.org (tick 'Add to PATH')")
    else:
        report("PASS", "Python >= 3.12", detail)


def check_venv() -> None:
    in_venv = sys.prefix != sys.base_prefix
    venv_dir = ROOT / ".venv"
    if in_venv:
        report("PASS", "Virtual environment", f"active: {sys.prefix}")
    elif venv_dir.exists():
        report("WARN", "Virtual environment", "exists but this check runs outside it -> use .venv\\Scripts\\python")
    else:
        report("WARN", "Virtual environment", "not created yet -> py -3.12 -m venv .venv")


def check_tool(name: str, required: bool, hint: str) -> None:
    path = shutil.which(name)
    if path:
        report("PASS", f"{name} on PATH", path)
    else:
        report("FAIL" if required else "INFO", f"{name} on PATH", f"not found -> {hint}")


def check_timezone() -> None:
    try:
        from zoneinfo import ZoneInfo

        ZoneInfo("Europe/Berlin")
        report("PASS", "IANA timezone data", "Europe/Berlin resolvable")
    except Exception:
        report("FAIL", "IANA timezone data",
               "Europe/Berlin not found -> pip install tzdata (installed automatically with the project)")


def check_packages() -> None:
    runtime = ["fastapi", "uvicorn", "pydantic", "pydantic_settings", "tzdata"]
    dev = ["pytest", "httpx2"]
    missing = [p for p in runtime if importlib.util.find_spec(p) is None]
    missing_dev = [p for p in dev if importlib.util.find_spec(p) is None]
    if missing:
        report("WARN", "Runtime packages", f"missing {missing} -> .venv\\Scripts\\python -m pip install -e \".[dev]\"")
    else:
        report("PASS", "Runtime packages", "fastapi, uvicorn, pydantic, pydantic-settings, tzdata")
    if missing_dev:
        report("WARN", "Dev/test packages", f"missing {missing_dev} -> pip install -e \".[dev]\"")
    else:
        report("PASS", "Dev/test packages", "pytest, httpx2")
    if importlib.util.find_spec("faster_whisper") is None:
        report("INFO", "Local Whisper (optional)", "not installed -> pip install -e \".[voice]\" for local_whisper")
    else:
        report("PASS", "Local Whisper (optional)", "faster-whisper installed")


def check_port(port: int = 8000) -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind(("127.0.0.1", port))
            report("PASS", f"Port {port} free", "127.0.0.1")
        except OSError:
            report("WARN", f"Port {port} free", "in use -> stop the other program or set JARVIS_PORT")


def check_files() -> None:
    needed = ["pyproject.toml", "app/main.py", "CLAUDE.md", "docs/PROJECT_STATUS.md", "app/static/main.js"]
    missing = [f for f in needed if not (ROOT / f).exists()]
    if missing:
        report("FAIL", "Project files", f"missing {missing} (run from the project folder)")
    else:
        report("PASS", "Project files", str(ROOT))
    if (ROOT / ".env").exists():
        report("INFO", ".env", "present (private, git-ignored); provider keys are read from it")
    else:
        report("INFO", ".env", "not present -> defaults are used (fake provider). Optional: copy .env.example .env")


def check_disk() -> None:
    free_mb = shutil.disk_usage(ROOT).free // (1024 * 1024)
    report("PASS" if free_mb > 500 else "WARN", "Free disk space", f"{free_mb} MB")


def check_powershell_policy() -> None:
    if os.name != "nt":
        return
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command", "Get-ExecutionPolicy"],
            capture_output=True, text=True, timeout=10, check=False,
        ).stdout.strip()
    except Exception:
        return
    if out in ("Restricted", "AllSigned"):
        report("INFO", "PowerShell execution policy",
               f"{out}: Activate.ps1 is blocked -> call .venv\\Scripts\\python directly (no activation needed)")
    else:
        report("PASS", "PowerShell execution policy", out)


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    report("INFO", "Operating system", f"{platform.system()} {platform.release()} ({platform.machine()})")
    check_python()
    check_venv()
    check_tool("git", True, "install Git for Windows from git-scm.com")
    check_tool("claude", False, "optional: Claude Code CLI for continuing development")
    check_timezone()
    check_packages()
    check_port()
    check_files()
    check_disk()
    check_powershell_policy()

    width = max(len(name) for _, name, _ in results)
    for status, name, detail in results:
        print(f"[{status:4}] {name:<{width}}  {detail}")
    failed = [r for r in results if r[0] == "FAIL"]
    print()
    print("Result:", "NOT READY - fix the FAIL items above." if failed else "Ready.")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
