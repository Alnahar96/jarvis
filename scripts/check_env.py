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


def check_v3() -> None:
    """0.3 capabilities: document libraries, OCR, browser, desktop automation, sandbox isolation."""
    docs = ["pypdf", "docx", "openpyxl", "pptx", "PIL", "yaml", "fpdf", "uharfbuzz", "psutil", "send2trash"]
    missing = [p for p in docs if importlib.util.find_spec(p) is None]
    if missing:
        report("WARN", "Document/system packages", f"missing {missing} -> pip install -e \".[dev]\" -c constraints.txt")
    else:
        report("PASS", "Document/system packages", "PDF, DOCX, XLSX, PPTX, images, YAML, PDF output, psutil, recycle bin")
    tesseract = shutil.which("tesseract") or next((p for p in (r"C:\Program Files\Tesseract-OCR\tesseract.exe",)
                                                   if os.path.isfile(p)), None)
    if tesseract:
        try:
            out = subprocess.run([tesseract, "--list-langs"], capture_output=True, text=True, timeout=15).stdout
            langs = {line.strip() for line in out.splitlines()[1:]}
        except Exception:
            langs = set()
        missing_langs = {"eng", "deu", "ara"} - langs
        report("PASS" if not missing_langs else "WARN", "OCR (Tesseract)",
               f"{tesseract}" + (f"; missing language data {sorted(missing_langs)}" if missing_langs else "; eng+deu+ara"))
    elif os.name == "nt" and importlib.util.find_spec("winrt") is not None:
        report("INFO", "OCR", "Windows OCR (winrt) available; Tesseract not installed")
    else:
        report("INFO", "OCR (optional)", "not installed -> scanned PDFs/images/screens cannot be read (see docs/WINDOWS_SETUP.md)")
    if importlib.util.find_spec("playwright") is None:
        report("INFO", "Browser automation (optional)", "pip install -e \".[browser]\" (Windows uses Microsoft Edge)")
    else:
        edge = os.name == "nt" and any(os.path.isfile(os.path.expandvars(p)) for p in (
            r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe", r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"))
        report("PASS", "Browser automation", "Playwright installed" + ("; Microsoft Edge found" if edge else ""))
    if os.name == "nt":
        report("PASS" if importlib.util.find_spec("pywinauto") else "INFO", "Desktop automation (UI Automation)",
               "pywinauto installed" if importlib.util.find_spec("pywinauto") else "pip install -e \".[windows]\"")
        report("INFO", "Sandbox isolation", "Job Object limits; network blocked for Python only (socket guard)")
    else:
        report("INFO", "Desktop automation", "Windows-only backend; this platform runs without desktop control")
        try:
            ok = subprocess.run(["unshare", "-rn", "true"], capture_output=True, timeout=5).returncode == 0
        except Exception:
            ok = False
        report("PASS" if ok else "INFO", "Sandbox network isolation",
               "network namespace (unshare -rn)" if ok else "socket guard only (no user namespaces)")


def check_v4() -> None:
    """0.4: optional multilingual embeddings, optional local AI (Ollama), first-run setup."""
    env = {}
    env_file = ROOT / ".env"
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8", errors="replace").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                key, _, value = line.partition("=")
                env[key.strip()] = value.strip()
    has_fastembed = importlib.util.find_spec("fastembed") is not None
    if env.get("JARVIS_EMBEDDINGS") == "local":
        report("PASS" if has_fastembed else "WARN", "Multilingual search model",
               "enabled (model downloads once on first use)" if has_fastembed
               else "enabled in .env but fastembed missing -> install.ps1 -Embeddings")
    else:
        report("INFO", "Multilingual search model", "off (keyword + local search; cross-language via the AI provider)")
    if env.get("JARVIS_PROVIDER") == "ollama" or env.get("JARVIS_OLLAMA_MODEL"):
        url = env.get("JARVIS_OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
        try:
            import json
            import urllib.request

            with urllib.request.urlopen(url + "/api/tags", timeout=3) as response:  # noqa: S310 - owner's local URL
                names = [m.get("name") for m in json.loads(response.read()).get("models", [])]
            model = env.get("JARVIS_OLLAMA_MODEL", "")
            ok = model in names or f"{model}:latest" in names
            report("PASS" if ok else "WARN", "Ollama (local AI)",
                   f"{len(names)} model(s); configured '{model}' {'found' if ok else 'NOT found -> ollama pull ' + model}")
        except Exception:
            report("WARN", "Ollama (local AI)", f"not reachable at {url} - start Ollama or choose another provider")
    data_dir = ROOT / "data"
    report("PASS" if (data_dir / ".setup-done").exists() else "INFO", "First-run setup",
           "done" if (data_dir / ".setup-done").exists() else "not run yet -> configure.ps1 (or python -m app.setup)")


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
    check_v3()
    check_v4()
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
