"""0.6.1 JARVIS doctor - Windows diagnostics, guided repair and a debug package.

    python -m app.doctor                  checks (readable)        doctor.ps1 runs this, even with a broken .venv
    python -m app.doctor --json           checks (machine-readable)
    python -m app.doctor --repair         show the repair plan: every change, nothing is modified
    python -m app.doctor --repair --apply apply it, asking before each action (--yes: no questions, except
                                          stopping a process, which always asks)
    python -m app.doctor --export         data/jarvis-doctor-<time>.zip for debugging in VS Code

Checks: Python and the virtual environment, installed packages against constraints.txt, `pip check`, loading of
native libraries (onnxruntime, numpy, ... - "DLL load failed" means the Visual C++ runtime is missing),
.env validity (setting names only, never values), folder location (OneDrive, path length), write access, disk
space, the configured port and which process holds it, running JARVIS and worker processes, the database, CPU,
RAM, GPU and driver, microphones and speakers, the Windows microphone privacy switch, execution policy, long
paths, Controlled Folder Access, Edge, Tesseract, Playwright, wake-word models, crash reports and logs.

This module imports only the standard library at load time, so it works when the installation is broken.
Nothing is uploaded. Everything written to the export passes the diagnostics sanitizer (no keys, user or
computer names, home path, folder paths, e-mail or IP addresses).
"""

from __future__ import annotations

import argparse
import importlib.metadata as md
import json
import os
import platform
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import zipfile
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
OK, WARN, FAIL, SKIP = "ok", "warn", "fail", "skip"
CORE_IMPORTS = ("fastapi", "uvicorn", "pydantic", "pydantic_settings", "pypdf", "docx", "openpyxl", "pptx", "PIL",
                "fpdf", "psutil", "yaml", "send2trash")
OPTIONAL_IMPORTS = ("onnxruntime", "numpy", "ctranslate2", "faster_whisper", "fastembed", "playwright",
                    "pywinauto", "comtypes", "pycaw", "espeakng_loader", "pystray", "websockets")
DLL_HINT = ("Install the Microsoft Visual C++ Redistributable (x64) from "
            "https://aka.ms/vs/17/release/vc_redist.x64.exe, then run the doctor again.")
Runner = Callable[[list[str], float], "tuple[int, str, str]"]


def run_command(argv: list[str], timeout: float = 20.0) -> tuple[int, str, str]:
    try:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, encoding="utf-8",
                              errors="replace", creationflags=flags, stdin=subprocess.DEVNULL)
        return proc.returncode, proc.stdout, proc.stderr
    except FileNotFoundError:
        return 127, "", f"{argv[0]}: not found"
    except subprocess.TimeoutExpired:
        return 124, "", "timed out"
    except OSError as exc:
        return 126, "", str(exc)


@dataclass
class Check:
    id: str
    area: str
    title: str
    status: str
    detail: str = ""
    data: dict[str, Any] = field(default_factory=dict)
    fixes: list[str] = field(default_factory=list)


@dataclass
class Env:
    root: Path = ROOT
    runner: Runner = run_command
    windows: bool = os.name == "nt"
    python: str = sys.executable
    env: dict[str, str] = field(default_factory=lambda: dict(os.environ))
    psutil: Any = None
    settings: Any = None
    settings_error: list[str] | None = None
    winreg: Any = None

    def __post_init__(self) -> None:
        if self.psutil is None:
            try:
                import psutil  # type: ignore[import-not-found]

                self.psutil = psutil
            except ImportError:
                self.psutil = False
        if self.winreg is None and self.windows:
            try:
                import winreg  # type: ignore[import-not-found]

                self.winreg = winreg
            except ImportError:
                self.winreg = False

    def powershell(self, script: str, timeout: float = 25.0) -> Any:
        """Run a PowerShell snippet that ends in ConvertTo-Json; None when it fails."""
        rc, out, _err = self.runner(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], timeout)
        if rc != 0 or not out.strip():
            return None
        try:
            data = json.loads(out)
        except ValueError:
            return None
        return data if isinstance(data, list) else [data]

    @property
    def data_dir(self) -> Path:
        if self.settings is not None:
            return Path(self.settings.resolved_data_dir)
        return self.root / "data"

    @property
    def port(self) -> int:
        return int(getattr(self.settings, "port", 0) or self.env.get("JARVIS_PORT") or 8000)


# ====================================================================== checks
def check_python(env: Env) -> list[Check]:
    v = sys.version_info
    status = OK if (v.major, v.minor) >= (3, 12) else FAIL
    checks = [Check("python.version", "python", "Python version", status, f"{platform.python_version()}"
                    + ("" if status == OK else " - JARVIS needs Python 3.12 or newer"),
                    fixes=[] if status == OK else ["install_python"])]
    venv_dir = env.root / ".venv"
    in_venv = sys.prefix != sys.base_prefix
    cfg = venv_dir / "pyvenv.cfg"
    if not venv_dir.is_dir():
        checks.append(Check("python.venv", "python", "Virtual environment (.venv)", FAIL, "missing - JARVIS is not "
                            "installed in this folder", fixes=["create_venv"]))
    else:
        home = None
        if cfg.is_file():
            for line in cfg.read_text("utf-8", errors="replace").splitlines():
                if line.strip().lower().startswith("home"):
                    home = line.split("=", 1)[1].strip()
        exe = venv_dir / ("Scripts/python.exe" if env.windows else "bin/python")
        if home and not Path(home).exists():
            checks.append(Check("python.venv", "python", "Virtual environment (.venv)", FAIL,
                                "broken: the Python it was created with is gone (uninstalled or updated)",
                                data={"in_venv": in_venv}, fixes=["recreate_venv"]))
        elif not exe.exists():
            checks.append(Check("python.venv", "python", "Virtual environment (.venv)", FAIL,
                                "broken: no python executable inside", fixes=["recreate_venv"]))
        else:
            checks.append(Check("python.venv", "python", "Virtual environment (.venv)", OK if in_venv else WARN,
                                "the doctor runs inside .venv" if in_venv else
                                "present, but the doctor was started with another Python - results about packages "
                                "describe that Python", data={"in_venv": in_venv}))
    return checks


def _pins(root: Path) -> dict[str, str]:
    pins = {}
    path = root / "constraints.txt"
    if path.is_file():
        for line in path.read_text("utf-8").splitlines():
            m = re.match(r"^\s*([A-Za-z0-9_.\-]+)\s*==\s*([^\s;#]+)", line)
            if m:
                pins[m.group(1).lower().replace("_", "-")] = m.group(2)
    return pins


def _core_requirements(root: Path) -> list[str]:
    text = (root / "pyproject.toml").read_text("utf-8") if (root / "pyproject.toml").is_file() else ""
    m = re.search(r"^dependencies\s*=\s*\[(.*?)\]", text, re.S | re.M)
    names = []
    for item in re.findall(r'"([^"]+)"', m.group(1) if m else ""):
        name = re.split(r"[<>=!;\[ ]", item, maxsplit=1)[0].strip()
        if name and ";" not in item:
            names.append(name.lower().replace("_", "-"))
    return names


def check_packages(env: Env) -> list[Check]:
    pins = _pins(env.root)
    missing, mismatched = [], []
    for name in _core_requirements(env.root):
        try:
            version = md.version(name)
        except md.PackageNotFoundError:
            missing.append(name)
            continue
        if name in pins and pins[name] != version:
            mismatched.append(f"{name} {version} (pinned {pins[name]})")
    for dist in md.distributions():
        name = (dist.metadata.get("Name") or "").lower().replace("_", "-")
        if name in pins and pins[name] != dist.version and not any(m.startswith(name + " ") for m in mismatched):
            mismatched.append(f"{name} {dist.version} (pinned {pins[name]})")
    checks = []
    if missing:
        checks.append(Check("packages.core", "python", "Required packages", FAIL, "missing: " + ", ".join(missing),
                            data={"missing": missing}, fixes=["reinstall_deps"]))
    else:
        checks.append(Check("packages.core", "python", "Required packages", OK, "all installed"))
    checks.append(Check("packages.pins", "python", "Versions match constraints.txt",
                        WARN if mismatched else OK,
                        ("differ: " + "; ".join(sorted(mismatched)[:12])) if mismatched else "all pinned versions",
                        data={"mismatched": sorted(mismatched)}, fixes=["reinstall_deps"] if mismatched else []))
    rc, out, err = env.runner([env.python, "-m", "pip", "check"], 60)
    if rc == 127:
        checks.append(Check("packages.pip_check", "python", "pip check", SKIP, "pip not available"))
    else:
        lines = [ln for ln in (out + err).splitlines() if ln.strip()]
        checks.append(Check("packages.pip_check", "python", "pip check (dependency conflicts)",
                            OK if rc == 0 else WARN, "no conflicts" if rc == 0 else "; ".join(lines[:6]),
                            fixes=[] if rc == 0 else ["reinstall_deps"]))
    return checks


IMPORT_PROBE = (
    "import importlib, json, sys\n"
    "out = {}\n"
    "for name in sys.argv[1:]:\n"
    "    try:\n"
    "        importlib.import_module(name); out[name] = 'ok'\n"
    "    except ModuleNotFoundError as exc:\n"
    "        out[name] = 'missing' if exc.name == name.split('.')[0] else f'error: {exc}'\n"
    "    except BaseException as exc:\n"
    "        out[name] = f'error: {type(exc).__name__}: {exc}'\n"
    "print(json.dumps(out))\n"
)


def check_imports(env: Env) -> list[Check]:
    names = list(CORE_IMPORTS) + list(OPTIONAL_IMPORTS)
    rc, out, err = env.runner([env.python, "-c", IMPORT_PROBE, *names], 120)
    try:
        result = json.loads(out.strip().splitlines()[-1]) if out.strip() else {}
    except (ValueError, IndexError):
        return [Check("imports", "python", "Loading libraries", FAIL, f"probe failed: {(err or out)[-300:]}",
                      fixes=["reinstall_deps"])]
    core_bad = {k: v for k, v in result.items() if k in CORE_IMPORTS and v != "ok"}
    opt_bad = {k: v for k, v in result.items() if k in OPTIONAL_IMPORTS and v.startswith("error")
               and not (k == "pystray" and not env.windows)}  # pystray needs a desktop session outside Windows
    checks = []
    dll = any("dll" in v.lower() for v in list(core_bad.values()) + list(opt_bad.values()))
    checks.append(Check("imports.core", "python", "Core libraries load", FAIL if core_bad else OK,
                        "; ".join(f"{k}: {v[:160]}" for k, v in core_bad.items()) or "all load",
                        data={"results": {k: v for k, v in result.items() if k in CORE_IMPORTS}},
                        fixes=(["vc_redist"] if dll else []) + (["reinstall_deps"] if core_bad else [])))
    installed = {k: v for k, v in result.items() if k in OPTIONAL_IMPORTS and v != "missing"}
    checks.append(Check("imports.optional", "python", "Optional libraries load", WARN if opt_bad else OK,
                        ("; ".join(f"{k}: {v[:160]}" for k, v in opt_bad.items()) + (f" - {DLL_HINT}" if dll else ""))
                        if opt_bad else f"installed and loading: {', '.join(sorted(installed)) or 'none'}",
                        data={"results": installed}, fixes=["vc_redist"] if dll else []))
    return checks


def check_settings(env: Env) -> list[Check]:
    env_file = env.root / ".env"
    checks = []
    if env.settings_error:
        checks.append(Check("settings.valid", "config", ".env settings", FAIL,
                            "invalid: " + ", ".join(env.settings_error), data={"invalid": env.settings_error},
                            fixes=["fix_env"]))
    elif env.settings is None:
        checks.append(Check("settings.valid", "config", ".env settings", SKIP, "could not load the settings module "
                            "(packages missing?)"))
    else:
        checks.append(Check("settings.valid", "config", ".env settings", OK, "valid"
                            + ("" if env_file.is_file() else " (no .env - defaults)")))
    if env_file.is_file() and env.settings is not None:
        known = {f"JARVIS_{name.upper()}" for name in type(env.settings).model_fields}
        unknown = []
        for line in env_file.read_text("utf-8", errors="replace").splitlines():
            m = re.match(r"^\s*(JARVIS_[A-Z0-9_]+)\s*=", line)
            if m and m.group(1) not in known:
                unknown.append(m.group(1))
        checks.append(Check("settings.unknown", "config", "Unknown names in .env", WARN if unknown else OK,
                            ("ignored (typo?): " + ", ".join(unknown)) if unknown else "none",
                            data={"unknown": unknown}))
    proxies = [k for k in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY") if env.env.get(k) or env.env.get(k.lower())]
    if proxies:
        checks.append(Check("settings.proxy", "config", "Proxy variables", WARN, "set: " + ", ".join(proxies)
                            + " - cloud AI requests go through this proxy"))
    return checks


def check_paths(env: Env) -> list[Check]:
    root = str(env.root)
    checks = []
    onedrive = any(env.env.get(k) and root.lower().startswith(env.env[k].lower())
                   for k in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial")) or "onedrive" in root.lower()
    issues = []
    if onedrive:
        issues.append("inside a OneDrive folder (syncing can lock or corrupt the database - move JARVIS to e.g. "
                      "C:\\JARVIS)")
    if len(root) > 120:
        issues.append(f"long path ({len(root)} characters) - some packages fail beyond 260")
    if not root.isascii():
        issues.append("non-ASCII characters in the path (some tools cannot handle them)")
    checks.append(Check("paths.location", "files", "JARVIS folder location", WARN if issues else OK,
                        "; ".join(issues) or "fine", data={"length": len(root), "onedrive": onedrive}))
    data = env.data_dir
    try:
        data.mkdir(parents=True, exist_ok=True)  # effect-ok: JARVIS data folder
        probe = data / f".doctor-write-test-{os.getpid()}"
        probe.write_text("ok", encoding="utf-8")  # effect-ok: write-access probe in JARVIS data
        probe.unlink()  # effect-ok: remove the probe
        checks.append(Check("paths.writable", "files", "Data folder writable", OK, "yes"))
    except OSError as exc:
        hint = " (Windows Controlled Folder Access may block it)" if env.windows else ""
        checks.append(Check("paths.writable", "files", "Data folder writable", FAIL,
                            f"cannot write: {type(exc).__name__}{hint}", fixes=["create_data_dir"]))
    try:
        usage = shutil.disk_usage(data if data.exists() else env.root)
        free_gb = usage.free / 1024 ** 3
        checks.append(Check("paths.disk", "files", "Free disk space", OK if free_gb >= 2 else WARN if free_gb >= 0.5
                            else FAIL, f"{free_gb:.1f} GB free", data={"free_gb": round(free_gb, 1)}))
    except OSError:
        pass
    return checks


def _is_jarvis(cmdline: list[str]) -> bool:
    joined = " ".join(cmdline).lower()
    return ("-m app" in joined or "app.main" in joined or "app\\__main__" in joined or "app/__main__" in joined) \
        and "doctor" not in joined


def check_port(env: Env) -> list[Check]:
    port = env.port
    holder = None
    ps = env.psutil
    if ps:
        try:
            for conn in ps.net_connections(kind="tcp"):
                if conn.laddr and conn.laddr.port == port and conn.status == "LISTEN" and conn.pid:
                    try:
                        proc = ps.Process(conn.pid)
                        holder = {"pid": conn.pid, "name": proc.name(), "jarvis": _is_jarvis(proc.cmdline())}
                    except Exception:  # noqa: BLE001 - another user's process
                        holder = {"pid": conn.pid, "name": "?", "jarvis": False}
                    break
        except Exception:  # noqa: BLE001 - access denied on some systems
            holder = None
    if holder is None:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            busy = sock.connect_ex(("127.0.0.1", port)) == 0
        if busy:
            holder = {"pid": None, "name": "unknown", "jarvis": False}
    if holder is None:
        return [Check("port", "network", f"Port {port}", OK, "free")]
    if holder["jarvis"]:
        return [Check("port", "network", f"Port {port}", OK, f"used by JARVIS itself (pid {holder['pid']})",
                      data=holder)]
    return [Check("port", "network", f"Port {port}", FAIL,
                  f"taken by {holder['name']} (pid {holder['pid']}) - JARVIS cannot start on it",
                  data=holder, fixes=["change_port"])]


def check_processes(env: Env) -> list[Check]:
    ps = env.psutil
    if not ps:
        return [Check("processes", "system", "Running processes", SKIP, "psutil not installed")]
    jarvis, workers, ollama = [], [], False
    for proc in ps.process_iter(["pid", "name", "cmdline"]):
        try:
            cmd = proc.info.get("cmdline") or []
            name = (proc.info.get("name") or "").lower()
        except Exception:  # noqa: BLE001
            continue
        if proc.info["pid"] == os.getpid():
            continue
        if _is_jarvis(cmd):
            jarvis.append(proc.info["pid"])
        elif any("isolated_worker" in part for part in cmd):
            workers.append(proc.info["pid"])
        if name.startswith("ollama"):
            ollama = True
    checks = [Check("processes.jarvis", "system", "Running JARVIS servers", WARN if len(jarvis) > 1 else OK,
                    f"{len(jarvis)} running" + (" - more than one: stop the extra ones (stop.ps1)" if len(jarvis) > 1
                                                 else ""), data={"pids": jarvis},
                    fixes=["stop_extra_jarvis"] if len(jarvis) > 1 else [])]
    orphan = workers if not jarvis else []
    checks.append(Check("processes.workers", "system", "Document worker processes", WARN if orphan else OK,
                        f"{len(orphan)} left over without a server" if orphan else f"{len(workers)} running",
                        data={"orphans": orphan}, fixes=["stop_orphan_workers"] if orphan else []))
    checks.append(Check("processes.ollama", "system", "Ollama", OK, "running" if ollama else "not running "
                        "(only needed for local models)"))
    return checks


def check_database(env: Env) -> list[Check]:
    path = Path(env.settings.resolved_db_path) if env.settings is not None else env.data_dir / "jarvis.db"
    if not path.exists():
        return [Check("database", "data", "Database", OK, "not created yet (first start creates it)")]
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=3)
        quick = conn.execute("PRAGMA quick_check").fetchone()[0]
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        journal = conn.execute("PRAGMA journal_mode").fetchone()[0]
        conn.close()
    except sqlite3.Error as exc:
        return [Check("database", "data", "Database", FAIL, f"cannot open: {exc}", fixes=["db_backup"])]
    expected = None
    try:
        from .db import SCHEMA_VERSION

        expected = SCHEMA_VERSION
    except Exception:  # noqa: BLE001
        pass
    wal = path.with_name(path.name + "-wal")
    data = {"quick_check": quick, "schema": version, "expected": expected, "journal": journal,
            "size_mb": round(path.stat().st_size / 1024 ** 2, 1),
            "wal_mb": round(wal.stat().st_size / 1024 ** 2, 1) if wal.exists() else 0}
    if quick != "ok":
        return [Check("database", "data", "Database", FAIL, f"integrity problem: {quick[:200]}", data=data,
                      fixes=["db_backup"])]
    if expected is not None and version > expected:
        return [Check("database", "data", "Database", FAIL, f"schema v{version} is newer than this JARVIS "
                      f"(v{expected}) - you started an older version on newer data", data=data)]
    note = f" (older: upgraded to v{expected} at the next start)" if expected is not None and version < expected else ""
    return [Check("database", "data", "Database", OK, f"ok, schema v{version}, {data['size_mb']} MB{note}", data=data)]


def check_hardware(env: Env) -> list[Check]:
    checks = []
    ps = env.psutil
    cpu = platform.processor() or platform.machine()
    ram = f"{ps.virtual_memory().total / 1024 ** 3:.1f} GB" if ps else "?"
    checks.append(Check("hardware.system", "hardware", "System", OK,
                        f"{platform.system()} {platform.release()} ({platform.version()}), {cpu}, "
                        f"{(os.cpu_count() or 0)} logical cores, {ram} RAM"))
    if env.windows:
        gpus = env.powershell("Get-CimInstance Win32_VideoController | Select-Object Name,DriverVersion,"
                              "DriverDate,AdapterRAM,Status | ConvertTo-Json -Compress")
        if gpus is None:
            checks.append(Check("hardware.gpu", "hardware", "Graphics adapter and driver", SKIP,
                                "PowerShell/CIM query failed"))
        else:
            items = [{"name": g.get("Name"), "driver": g.get("DriverVersion"), "status": g.get("Status"),
                      "driver_date": str(g.get("DriverDate") or "")[:40]} for g in gpus]
            bad = [i for i in items if (i["status"] or "OK") != "OK"]
            checks.append(Check("hardware.gpu", "hardware", "Graphics adapter and driver", WARN if bad else OK,
                                "; ".join(f"{i['name']} (driver {i['driver']}, {i['status']})" for i in items),
                                data={"adapters": items}))
        rc, out, _ = env.runner(["nvidia-smi", "--query-gpu=name,driver_version,memory.total",
                                 "--format=csv,noheader"], 10)
        if rc == 0 and out.strip():
            checks.append(Check("hardware.nvidia", "hardware", "NVIDIA driver", OK, out.strip().splitlines()[0]))
        audio = env.powershell("Get-PnpDevice -Class AudioEndpoint -PresentOnly | Select-Object FriendlyName,"
                               "Status,InstanceId | ConvertTo-Json -Compress")
        checks += _audio_checks(audio)
        checks += _mic_privacy(env)
    else:
        rc, out, _ = env.runner(["nvidia-smi", "--query-gpu=name,driver_version", "--format=csv,noheader"], 10)
        checks.append(Check("hardware.gpu", "hardware", "GPU", OK, out.strip().splitlines()[0] if rc == 0 and
                            out.strip() else "no NVIDIA GPU / driver found (not needed)"))
        rc_in, out_in, _ = env.runner(["arecord", "-l"], 10)
        rc_out, out_out, _ = env.runner(["aplay", "-l"], 10)
        mics = len(re.findall(r"^card \d+", out_in, re.M)) if rc_in == 0 else None
        spk = len(re.findall(r"^card \d+", out_out, re.M)) if rc_out == 0 else None
        checks.append(Check("hardware.microphone", "audio", "Microphones", SKIP if mics is None else
                            (OK if mics else WARN), "arecord not available" if mics is None else f"{mics} found"))
        checks.append(Check("hardware.speaker", "audio", "Speakers", SKIP if spk is None else (OK if spk else WARN),
                            "aplay not available" if spk is None else f"{spk} found"))
    return checks


def _audio_checks(audio: list[dict[str, Any]] | None) -> list[Check]:
    if audio is None:
        return [Check("hardware.audio", "audio", "Microphones and speakers", SKIP, "PowerShell query failed")]
    capture = [a for a in audio if "{0.0.1." in str(a.get("InstanceId", ""))]
    render = [a for a in audio if "{0.0.0." in str(a.get("InstanceId", ""))]

    def describe(items: list[dict[str, Any]]) -> str:
        return "; ".join(f"{a.get('FriendlyName')} ({a.get('Status')})" for a in items) or "none"

    def status(items: list[dict[str, Any]]) -> str:
        if not items:
            return WARN
        return OK if any(a.get("Status") == "OK" for a in items) else WARN

    return [Check("hardware.microphone", "audio", "Microphones", status(capture), describe(capture),
                  data={"count": len(capture)}),
            Check("hardware.speaker", "audio", "Speakers / headphones", status(render), describe(render),
                  data={"count": len(render)})]


def _reg_value(env: Env, hive: str, key: str, name: str) -> Any:
    reg = env.winreg
    if not reg:
        return None
    try:
        with reg.OpenKey(getattr(reg, hive), key) as handle:
            return reg.QueryValueEx(handle, name)[0]
    except OSError:
        return None


def _mic_privacy(env: Env) -> list[Check]:
    base = r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone"
    machine = _reg_value(env, "HKEY_LOCAL_MACHINE", base, "Value")
    user = _reg_value(env, "HKEY_CURRENT_USER", base, "Value")
    desktop = _reg_value(env, "HKEY_CURRENT_USER", base + r"\NonPackaged", "Value")
    denied = [n for n, v in (("device", machine), ("user", user), ("desktop apps", desktop)) if v == "Deny"]
    if machine is None and user is None and desktop is None:
        return [Check("windows.mic_privacy", "audio", "Windows microphone permission", SKIP, "not readable")]
    return [Check("windows.mic_privacy", "audio", "Windows microphone permission", FAIL if denied else OK,
                  ("blocked for: " + ", ".join(denied) + " - browsers cannot use the microphone") if denied
                  else "allowed", fixes=["open_mic_privacy"] if denied else [])]


def check_windows(env: Env) -> list[Check]:
    if not env.windows:
        return [Check("windows", "windows", "Windows-specific checks", SKIP, "not running on Windows")]
    checks = []
    policies = env.powershell("Get-ExecutionPolicy -List | Select-Object Scope,@{n='Policy';e={\"$($_.ExecutionPolicy)\"}}"
                              " | ConvertTo-Json -Compress")
    if policies is not None:
        effective = {p.get("Scope"): p.get("Policy") for p in policies}
        blocked = any(effective.get(s) in ("Restricted", "AllSigned") for s in ("MachinePolicy", "UserPolicy"))
        checks.append(Check("windows.execution_policy", "windows", "PowerShell execution policy",
                            WARN if blocked else OK,
                            ("set by Group Policy to " + ", ".join(f"{k}={v}" for k, v in effective.items()
                                                                    if v not in ("Undefined", None))
                             + " - the .ps1 scripts may be refused; ask your administrator") if blocked else
                            "scripts run with -ExecutionPolicy Bypass (as the docs show)", data=effective))
    long_paths = _reg_value(env, "HKEY_LOCAL_MACHINE", r"SYSTEM\CurrentControlSet\Control\FileSystem",
                            "LongPathsEnabled")
    checks.append(Check("windows.long_paths", "windows", "Long paths (> 260 characters)",
                        OK if long_paths == 1 else (WARN if len(str(env.root)) > 120 else OK),
                        "enabled" if long_paths == 1 else "disabled (fine for short install paths like C:\\JARVIS)"))
    cfa = env.powershell("Get-MpPreference | Select-Object EnableControlledFolderAccess | ConvertTo-Json -Compress")
    if cfa is not None:
        on = (cfa[0] or {}).get("EnableControlledFolderAccess") in (1, "1", True)
        checks.append(Check("windows.controlled_folders", "windows", "Controlled Folder Access (Defender)",
                            WARN if on else OK, "on - it can silently block JARVIS from writing into Documents/"
                            "Desktop; allow python.exe in Windows Security" if on else "off"))
    edge = any(Path(p).is_file() for p in (
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"))
    checks.append(Check("windows.edge", "windows", "Microsoft Edge", OK if edge else WARN,
                        "installed" if edge else "not found (needed for browser automation with the Edge channel)"))
    return checks


def check_components(env: Env) -> list[Check]:
    checks = []
    tess = shutil.which("tesseract") or next((p for p in (r"C:\Program Files\Tesseract-OCR\tesseract.exe",)
                                              if Path(p).is_file()), None)
    checks.append(Check("components.tesseract", "components", "Tesseract OCR", OK if tess else WARN,
                        "found" if tess else "not found - scanned PDFs and screen text need it (install.ps1 offers it)"))
    pw_dirs = [Path(env.env.get("PLAYWRIGHT_BROWSERS_PATH", "")) if env.env.get("PLAYWRIGHT_BROWSERS_PATH") else None,
               Path(env.env.get("LOCALAPPDATA", "")) / "ms-playwright" if env.windows else Path.home() / ".cache"
               / "ms-playwright"]
    has_pw = any(d is not None and d.is_dir() and any(d.iterdir()) for d in pw_dirs if d is not None)
    channel = getattr(env.settings, "browser_channel", "msedge") if env.settings is not None else "msedge"
    checks.append(Check("components.browser", "components", "Browser for automation",
                        OK if (has_pw or channel == "msedge") else WARN,
                        "Edge channel" if channel == "msedge" else ("Playwright browsers installed" if has_pw else
                                                                     "no Playwright browser - run the repair"),
                        fixes=[] if (has_pw or channel == "msedge") else ["install_browser"]))
    try:
        has_onnx = __import__("importlib.util").util.find_spec("onnxruntime") is not None
    except Exception:  # noqa: BLE001
        has_onnx = False
    if has_onnx:
        folder = env.data_dir / "models" / "wakeword"
        files = ("melspectrogram.onnx", "embedding_model.onnx", "hey_jarvis_v0.1.onnx")
        have = all((folder / f).is_file() for f in files)
        checks.append(Check("components.wakeword", "components", "\"Hey JARVIS\" models", OK if have else WARN,
                            "installed" if have else "not downloaded (hands-free wake word unavailable)",
                            fixes=[] if have else ["fetch_wake_models"]))
    return checks


def check_history(env: Env) -> list[Check]:
    checks = []
    try:
        from .crash import recent

        crashes = recent(env.settings, 5)
    except Exception:  # noqa: BLE001
        crashes = []
    checks.append(Check("history.crashes", "history", "Crash reports", WARN if crashes else OK,
                        "; ".join(f"{c['time']} {c['type']} at {c['at']} ({c['where']})" for c in crashes[:3])
                        or "none", data={"recent": crashes}))
    fault = env.data_dir / "crash" / "fault.log"
    if fault.is_file() and fault.stat().st_size > 0:
        checks.append(Check("history.fault", "history", "Hard crashes (fault.log)", WARN,
                            f"{fault.stat().st_size} bytes recorded - include the export when asking for help"))
    logs = env.data_dir / "logs"
    errs = sorted(logs.glob("*.err.log"), key=lambda p: p.stat().st_mtime) if logs.is_dir() else []
    if errs:
        lines = errs[-1].read_text("utf-8", errors="replace").splitlines()
        tracebacks = sum(1 for ln in lines if ln.startswith("Traceback"))
        checks.append(Check("history.log", "history", "Newest error log", WARN if tracebacks else OK,
                            f"{errs[-1].name}: {tracebacks} tracebacks in {len(lines)} lines"))
    return checks


CHECKS: tuple[Callable[[Env], list[Check]], ...] = (
    check_python, check_packages, check_imports, check_settings, check_paths, check_port, check_processes,
    check_database, check_hardware, check_windows, check_components, check_history)


def load_settings(env: Env) -> None:
    try:
        from pydantic import ValidationError

        from .config import Settings
    except Exception:  # noqa: BLE001 - packages missing: the doctor still runs
        return
    try:
        env.settings = Settings()
    except ValidationError as exc:
        env.settings_error = sorted({"JARVIS_" + ".".join(str(p) for p in e.get("loc", ())).upper()
                                     for e in exc.errors()})
    except Exception as exc:  # noqa: BLE001
        env.settings_error = [f"settings could not load: {type(exc).__name__}"]


def run_checks(env: Env | None = None) -> list[Check]:
    env = env or Env()
    if env.settings is None and env.settings_error is None:
        load_settings(env)
    results: list[Check] = []
    for fn in CHECKS:
        try:
            results += fn(env)
        except Exception as exc:  # noqa: BLE001 - one broken check never hides the others
            results.append(Check(fn.__name__.removeprefix("check_"), "doctor", fn.__name__, SKIP,
                                 f"check failed: {type(exc).__name__}: {exc}"))
    return results


# ====================================================================== repair plan
@dataclass
class Change:
    kind: str          # command | file_edit | process_stop | open | manual | mkdir | copy
    description: str
    argv: list[str] = field(default_factory=list)
    path: str = ""
    before: list[str] = field(default_factory=list)   # file_edit: affected lines (values masked)
    after: list[str] = field(default_factory=list)
    pid: int | None = None


@dataclass
class Action:
    id: str
    title: str
    why: str
    changes: list[Change]
    automatic: bool = True        # False: instructions only (needs admin rights or a person)
    reversible: str = ""


def _venv_python(env: Env) -> str:
    return str(env.root / ".venv" / ("Scripts/python.exe" if env.windows else "bin/python"))


def _extras(env: Env) -> str:
    present = []
    for extra, module in (("voice", "faster_whisper"), ("browser", "playwright"), ("embeddings", "fastembed"),
                          ("wakeword", "onnxruntime"), ("tts", "espeakng_loader"), ("desktop", "pystray")):
        try:
            if __import__("importlib.util").util.find_spec(module) is not None:
                present.append(extra)
        except Exception:  # noqa: BLE001
            continue
    if env.windows:
        present.append("windows")
    return f"{env.root}[{','.join(present)}]" if present else str(env.root)


def _mask(line: str) -> str:
    return re.sub(r"=(.*)$", lambda m: "=<value hidden>" if m.group(1).strip() else "=", line)


def _free_port(start: int) -> int:
    for port in range(start + 1, start + 50):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            if sock.connect_ex(("127.0.0.1", port)) != 0:
                return port
    return start + 1


def plan(checks: list[Check], env: Env | None = None) -> list[Action]:
    env = env or Env()
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    wanted: list[str] = []
    for c in checks:
        for fix in c.fixes:
            if fix not in wanted:
                wanted.append(fix)
    by_id = {c.id: c for c in checks}
    py = _venv_python(env)
    actions: list[Action] = []
    for fix in wanted:
        if fix == "install_python":
            actions.append(Action(fix, "Install Python 3.12", "JARVIS needs Python 3.12 or newer",
                                  [Change("manual", "winget install -e --id Python.Python.3.12  (or python.org)")],
                                  automatic=False))
        elif fix in ("create_venv", "recreate_venv"):
            changes = []
            if (env.root / ".venv").exists():
                changes.append(Change("copy", f"rename the broken .venv to .venv.broken-{stamp} (kept, delete it "
                                      "later yourself)", path=f".venv -> .venv.broken-{stamp}"))
            base = ["py", "-3.12"] if env.windows else [sys.executable]
            changes += [Change("command", "create a fresh virtual environment",
                               argv=[*base, "-m", "venv", str(env.root / ".venv")]),
                        Change("command", "install JARVIS and its pinned dependencies",
                               argv=[py, "-m", "pip", "install", "-e", _extras(env), "-c",
                                     str(env.root / "constraints.txt")])]
            actions.append(Action(fix, "Recreate the virtual environment", by_id.get("python.venv",
                                  Check("", "", "", "")).detail or "no .venv", changes,
                                  reversible=f"the old one stays as .venv.broken-{stamp}"))
        elif fix == "reinstall_deps":
            actions.append(Action(fix, "Reinstall the pinned packages", "packages missing, conflicting or not "
                                  "matching constraints.txt",
                                  [Change("command", "reinstall with the versions from constraints.txt",
                                          argv=[py, "-m", "pip", "install", "-e", _extras(env), "-c",
                                                str(env.root / "constraints.txt")])],
                                  reversible="pip can install the previous versions again"))
        elif fix == "vc_redist":
            actions.append(Action(fix, "Install the Visual C++ runtime", "a native library failed with a DLL error",
                                  [Change("manual", DLL_HINT)], automatic=False))
        elif fix == "fix_env":
            invalid = set(by_id["settings.valid"].data.get("invalid", [])) if "settings.valid" in by_id else set()
            env_file = env.root / ".env"
            lines = env_file.read_text("utf-8", errors="replace").splitlines() if env_file.is_file() else []
            affected = [ln for ln in lines if (m := re.match(r"^\s*(JARVIS_[A-Z0-9_]+)\s*=", ln)) and
                        any(m.group(1).startswith(i) for i in invalid)]
            if affected:
                actions.append(Action(fix, "Disable invalid settings in .env", "these values are rejected, so "
                                      "JARVIS would not start", [
                                          Change("copy", f"back up .env to .env.bak-{stamp}",
                                                 path=f".env -> .env.bak-{stamp}"),
                                          Change("file_edit", "comment out the invalid lines (defaults apply)",
                                                 path=".env", before=[_mask(a) for a in affected],
                                                 after=["# disabled by doctor: " + _mask(a) for a in affected])],
                                      reversible=f"restore .env.bak-{stamp}"))
        elif fix == "change_port":
            new = _free_port(env.port)
            actions.append(Action(fix, f"Use port {new} instead of {env.port}", by_id["port"].detail, [
                Change("copy", f"back up .env to .env.bak-{stamp}", path=f".env -> .env.bak-{stamp}"),
                Change("file_edit", "set the port", path=".env", before=[f"JARVIS_PORT={env.port}"],
                       after=[f"JARVIS_PORT={new}"])],
                reversible=f"restore .env.bak-{stamp}; the other program is not touched"))
        elif fix in ("stop_extra_jarvis", "stop_orphan_workers"):
            key = "processes.jarvis" if fix == "stop_extra_jarvis" else "processes.workers"
            pids = by_id[key].data.get("pids" if fix == "stop_extra_jarvis" else "orphans", [])
            if fix == "stop_extra_jarvis":
                pids = pids[1:]  # keep the first server
            actions.append(Action(fix, "Stop extra JARVIS processes" if fix == "stop_extra_jarvis" else
                                  "Stop left-over worker processes", by_id[key].detail,
                                  [Change("process_stop", f"stop process {pid}", pid=pid) for pid in pids]))
        elif fix == "create_data_dir":
            actions.append(Action(fix, "Create the data folder", by_id["paths.writable"].detail,
                                  [Change("mkdir", "create the data folder", path=str(env.data_dir))]))
        elif fix == "db_backup":
            db = Path(env.settings.resolved_db_path) if env.settings is not None else env.data_dir / "jarvis.db"
            actions.append(Action(fix, "Back up the database", by_id["database"].detail, [
                Change("copy", "copy the database before anything else", path=f"{db} -> {db}.bak-{stamp}"),
                Change("manual", "then follow docs/RUNBOOK.md 'Restore a backup' - the doctor never rewrites "
                       "your database")], reversible="nothing is changed"))
        elif fix == "open_mic_privacy":
            actions.append(Action(fix, "Open the Windows microphone settings", by_id["windows.mic_privacy"].detail, [
                Change("open", "turn on 'Microphone access' and 'Let desktop apps access your microphone'",
                       argv=["explorer.exe", "ms-settings:privacy-microphone"])], reversible="a settings page only"))
        elif fix == "install_browser":
            actions.append(Action(fix, "Install the Playwright browser", "browser automation needs it", [
                Change("command", "download Chromium for Playwright", argv=[py, "-m", "playwright", "install",
                                                                            "chromium"])]))
        elif fix == "fetch_wake_models":
            actions.append(Action(fix, "Download the \"Hey JARVIS\" models", "hands-free wake word", [
                Change("command", "download and verify (SHA-256 pinned)",
                       argv=[py, str(env.root / "scripts" / "wakeword_model.py"), "fetch"])]))
    return actions


def render_plan(actions: list[Action]) -> str:
    if not actions:
        return "Nothing to repair."
    out = ["Repair plan - nothing has been changed yet:", ""]
    for i, a in enumerate(actions, 1):
        out.append(f"{i}. {a.title}" + ("" if a.automatic else "  [instructions only]"))
        out.append(f"   why: {a.why}")
        for ch in a.changes:
            if ch.kind == "command":
                out.append(f"   - run: {' '.join(ch.argv)}")
            elif ch.kind == "file_edit":
                out.append(f"   - edit {ch.path}:")
                out += [f"       - {line}" for line in ch.before] + [f"       + {line}" for line in ch.after]
            elif ch.kind == "process_stop":
                out.append(f"   - stop process {ch.pid} (asks again before stopping)")
            elif ch.kind in ("copy", "mkdir", "open"):
                out.append(f"   - {ch.description}" + (f": {ch.path}" if ch.path else ""))
            else:
                out.append(f"   - you: {ch.description}")
        if a.reversible:
            out.append(f"   undo: {a.reversible}")
        out.append("")
    return "\n".join(out)


def apply_action(action: Action, env: Env, confirm: Callable[[str], bool], log: list[dict[str, Any]]) -> bool:
    if not action.automatic:
        log.append({"action": action.id, "result": "instructions shown"})
        return False
    for ch in action.changes:
        entry: dict[str, Any] = {"action": action.id, "change": ch.description}
        try:
            if ch.kind == "command":
                rc, out, err = env.runner(ch.argv, 1800)
                entry.update(rc=rc, output=(out + err)[-2000:])
                if rc != 0:
                    log.append(entry)
                    return False
            elif ch.kind == "copy":
                src, dst = (part.strip() for part in ch.path.split("->"))
                src_p = env.root / src if not Path(src).is_absolute() else Path(src)
                if src == ".venv":
                    src_p.rename(env.root / dst)  # effect-ok: repair keeps the broken .venv (owner-approved)
                elif src_p.exists():
                    dst_p = src_p.with_name(Path(dst).name)
                    shutil.copy2(src_p, dst_p)  # effect-ok: repair backup the owner approved (preview shown)
                entry["result"] = "done"
            elif ch.kind == "mkdir":
                Path(ch.path).mkdir(parents=True, exist_ok=True)  # effect-ok: repair: owner-approved data folder
                entry["result"] = "done"
            elif ch.kind == "file_edit":
                target = env.root / ch.path
                lines = target.read_text("utf-8").splitlines() if target.exists() else []
                if action.id == "change_port":
                    lines = [ln for ln in lines if not re.match(r"^\s*JARVIS_PORT\s*=", ln)] + ch.after
                else:
                    keys = [b.split("=", 1)[0].strip() for b in ch.before]
                    lines = [("# disabled by doctor: " + ln) if any(ln.strip().startswith(k + "=") or
                                                                    ln.strip().startswith(k + " =") for k in keys)
                             else ln for ln in lines]
                target.write_text("\n".join(lines) + "\n", encoding="utf-8")  # effect-ok: repair: owner-approved .env edit with backup
                entry["result"] = "done"
            elif ch.kind == "process_stop":
                if not confirm(f"Stop process {ch.pid} now?"):
                    entry["result"] = "skipped by you"
                    log.append(entry)
                    continue
                if env.psutil:
                    env.psutil.Process(ch.pid).terminate()
                entry["result"] = "stopped"
            elif ch.kind == "open":
                env.runner(ch.argv, 10)
                entry["result"] = "opened"
        except Exception as exc:  # noqa: BLE001
            entry["error"] = f"{type(exc).__name__}: {exc}"
            log.append(entry)
            return False
        log.append(entry)
    return True


def repair(env: Env, actions: list[Action], *, yes: bool, ask: Callable[[str], bool]) -> list[dict[str, Any]]:
    log: list[dict[str, Any]] = []
    for action in actions:
        if not action.automatic:
            log.append({"action": action.id, "result": "instructions shown"})
            continue
        if not yes and not ask(f"Apply '{action.title}'?"):
            log.append({"action": action.id, "result": "skipped by you"})
            continue
        apply_action(action, env, ask, log)
    folder = env.data_dir
    folder.mkdir(parents=True, exist_ok=True)  # effect-ok: JARVIS data folder
    (folder / f"repair-log-{datetime.now():%Y%m%d-%H%M%S}.json").write_text(  # effect-ok: repair log in JARVIS data
        json.dumps(log, indent=2, ensure_ascii=False), encoding="utf-8")
    return log


# ====================================================================== export for VS Code
LAUNCH_JSON = {
    "version": "0.2.0",
    "configurations": [
        {"name": "JARVIS server (debug)", "type": "debugpy", "request": "launch", "module": "app",
         "cwd": "${workspaceFolder}", "env": {"JARVIS_LOG_LEVEL": "DEBUG"}, "justMyCode": False},
        {"name": "JARVIS doctor", "type": "debugpy", "request": "launch", "module": "app.doctor",
         "cwd": "${workspaceFolder}"},
        {"name": "Tests (current file)", "type": "debugpy", "request": "launch", "module": "pytest",
         "args": ["-q", "${file}"], "cwd": "${workspaceFolder}"},
    ],
}
TASKS_JSON = {
    "version": "2.0.0",
    "tasks": [
        {"label": "JARVIS: doctor", "type": "shell", "command": ".venv\\Scripts\\python -m app.doctor",
         "problemMatcher": []},
        {"label": "JARVIS: tests", "type": "shell", "command": ".venv\\Scripts\\python -m pytest -q",
         "problemMatcher": []},
    ],
}
README_VSCODE = """# JARVIS doctor package

Created by `python -m app.doctor --export`. Secrets, user/computer names, your home path, folder paths, e-mail and
IP addresses were replaced by placeholders. Look through it before you send it to anyone.

* `report.md` / `report.json` - every check with its result; `repair-plan.txt` - what the repair would change.
* `crash/` - crash reports. Each frame is `file:line` relative to the JARVIS folder (e.g. `app/main.py:123`).
* `logs/` - the end of the newest logs. `pip-freeze.txt` - installed package versions.

Debugging in VS Code: open the JARVIS folder (not this package), copy `.vscode/` from here into it, install the
Python extension, select `.venv` as interpreter, then Run and Debug -> "JARVIS server (debug)". Ctrl+P and a
`file:line` from a crash report jumps to the line.
"""


def _sanitizer(env: Env) -> Any:
    from .diagnose import Sanitizer, _private_values

    secrets = []
    if env.settings is not None:
        for name in ("gemini", "openai"):
            try:
                key = env.settings.api_key(name)
            except Exception:  # noqa: BLE001
                key = None
            if key:
                secrets.append(key)
    secrets += [v for k, v in env.env.items()
                if any(t in k.upper() for t in ("KEY", "TOKEN", "SECRET", "PASSWORD")) and v and len(v) >= 8]
    try:
        folders, extra = _private_values(env.settings)
    except Exception:  # noqa: BLE001
        folders, extra = [str(env.data_dir)], []
    sanitizer = Sanitizer(secrets=secrets, folders=[f for f in folders if f != str(env.data_dir)], extra=extra)
    for path in (str(env.data_dir), str(env.root)):  # data folder first: it is usually inside the JARVIS folder
        sanitizer._add(path, "<JARVIS-DATA>" if path == str(env.data_dir) else "<JARVIS>")
        sanitizer._add(path.replace("\\", "/"), "<JARVIS-DATA>" if path == str(env.data_dir) else "<JARVIS>")
    return sanitizer


def render(checks: list[Check]) -> str:
    marks = {OK: "[ OK ]", WARN: "[WARN]", FAIL: "[FAIL]", SKIP: "[SKIP]"}
    out = []
    order: list[str] = []
    for c in checks:
        if c.area not in order:
            order.append(c.area)
    for area in order:
        out.append(f"\n{area.upper()}")
        out += [f"  {marks[c.status]} {c.title}: {c.detail}" for c in checks if c.area == area]
    counts = {s: sum(1 for c in checks if c.status == s) for s in (OK, WARN, FAIL, SKIP)}
    out.append(f"\n{counts[FAIL]} failed, {counts[WARN]} warnings, {counts[OK]} ok, {counts[SKIP]} skipped")
    return "\n".join(out).lstrip("\n")


def export(env: Env, checks: list[Check], out_dir: Path | None = None) -> Path:
    from . import __version__

    sanitizer = _sanitizer(env)
    report = {"jarvis": __version__, "generated": datetime.now().isoformat(timespec="seconds"),
              "platform": f"{platform.system()} {platform.release()} {platform.machine()}",
              "python": platform.python_version(), "checks": [asdict(c) for c in checks]}
    actions = plan(checks, env)
    out_dir = out_dir or env.data_dir
    out_dir.mkdir(parents=True, exist_ok=True)  # effect-ok: export into JARVIS data
    path = out_dir / f"jarvis-doctor-{datetime.now():%Y%m%d-%H%M%S}.zip"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("report.json", json.dumps(sanitizer.data(report), indent=2, ensure_ascii=False, default=str))
        zf.writestr("report.md", sanitizer.text(f"# JARVIS {__version__} doctor\n\n```\n{render(checks)}\n```\n"))
        zf.writestr("repair-plan.txt", sanitizer.text(render_plan(actions)))
        zf.writestr("README_VSCODE.md", README_VSCODE)
        zf.writestr(".vscode/launch.json", json.dumps(LAUNCH_JSON, indent=2))
        zf.writestr(".vscode/tasks.json", json.dumps(TASKS_JSON, indent=2))
        crash = env.data_dir / "crash"
        if crash.is_dir():
            for item in sorted(crash.glob("crash-*.json"))[-10:]:
                zf.writestr(f"crash/{item.name}", sanitizer.text(item.read_text("utf-8", errors="replace")))
            fault = crash / "fault.log"
            if fault.is_file():
                zf.writestr("crash/fault.log", sanitizer.text(fault.read_text("utf-8", errors="replace")[-20000:]))
        logs = env.data_dir / "logs"
        if logs.is_dir():
            for item in sorted(logs.glob("*.log"), key=lambda p: p.stat().st_mtime)[-3:]:
                tail = "\n".join(item.read_text("utf-8", errors="replace").splitlines()[-300:])
                zf.writestr(f"logs/{item.name}", sanitizer.text(tail))
        rc, out, _ = env.runner([env.python, "-m", "pip", "freeze"], 60)
        if rc == 0:
            zf.writestr("pip-freeze.txt", sanitizer.text(out))
    return path


# ====================================================================== command line
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.doctor", description="JARVIS diagnostics and repair")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    parser.add_argument("--repair", action="store_true", help="show the repair plan (changes nothing)")
    parser.add_argument("--apply", action="store_true", help="with --repair: apply the plan, asking first")
    parser.add_argument("--yes", action="store_true", help="with --apply: do not ask (process stops still ask)")
    parser.add_argument("--export", action="store_true", help="write a sanitized debug package (zip)")
    args = parser.parse_args(argv)
    env = Env()
    checks = run_checks(env)
    if args.json:
        print(json.dumps(_sanitizer(env).data([asdict(c) for c in checks]), indent=2, ensure_ascii=False))
    else:
        print(render(checks))
    if args.repair:
        actions = plan(checks, env)
        print("\n" + render_plan(actions))
        if args.apply and actions:
            def ask(question: str) -> bool:
                try:
                    return input(f"{question} [y/N] ").strip().lower() in ("y", "yes", "j", "ja")
                except EOFError:
                    return False

            log = repair(env, actions, yes=args.yes, ask=ask)
            for entry in log:
                print(f"  {entry.get('action')}: {entry.get('result') or entry.get('error') or entry.get('rc')}")
    if args.export:
        print(f"\nSaved (sanitized): {export(env, checks)}")
    return 1 if any(c.status == FAIL for c in checks) else 0


if __name__ == "__main__":
    raise SystemExit(main())
