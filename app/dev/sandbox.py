"""Running project tests and installing dependencies - OFF by default (0.5, audit finding AUDIT-003).

There is no operating-system sandbox for untrusted code in this version (Windows: no AppContainer / Windows
Sandbox integration; Linux: no bubblewrap integration). Therefore:

- JARVIS_CODE_EXECUTION=off (default): run_tests / install_dependencies are not offered to the model at all.
- JARVIS_CODE_EXECUTION=trusted_only: they run only for folders the owner explicitly marked "trusted code" (code
  the owner wrote or fully trusts), after an approval that says plainly that the code is NOT isolated.

What a run does (damage control for honest mistakes - NOT a security boundary):
1. copies the project into data/sandbox/<id> (skipping .git, virtualenvs, node_modules, protected files);
2. starts only fixed templates (pytest, unittest, compileall, npm test) - never a model-written command line or
   a shell - with a scrubbed environment (no API keys, tokens, proxies; HOME/TEMP inside the copy);
3. limits CPU time, memory, file size and process count (POSIX rlimits / a Windows Job Object), wall-clock time
   and captured output; the whole process tree is killed on timeout, cancel, STOP and when JARVIS itself dies
   (Linux: PR_SET_PDEATHSIG; Windows: Job Object kill-on-close);
4. Linux: a fresh network namespace when `unshare -rn` works; otherwise a Python socket hook that is trivially
   bypassed by the code (it is NOT a network block and is not described as one);
5. deletes the copy afterwards.

The code still runs as the owner's user: it can read every file the owner can read and, on Windows, use the
network. Only run code you trust.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from ..permissions.paths import is_protected_name
from ..tool_errors import ToolError
from .logs import parse_errors

COPY_SKIP = {".git", ".hg", ".svn", "node_modules", ".venv", "venv", "env", "__pycache__", ".mypy_cache",
             ".pytest_cache", ".ruff_cache", ".tox", "dist", "build", ".idea", ".vs", ".vscode"}
MAX_COPY_BYTES = 300 * 1024 * 1024
SAFE_ENV = ("PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE",
            "LANG", "LC_ALL", "TZ")
SOCKET_GUARD = '''
import socket as _s
_real_connect = _s.socket.connect
_real_connect_ex = _s.socket.connect_ex
def _local(address):
    try:
        host = address[0] if isinstance(address, tuple) else address
        return host in ("127.0.0.1", "::1", "localhost") or isinstance(address, (str, bytes))
    except Exception:
        return False
def _connect(self, address):
    if not _local(address):
        raise OSError("network access is disabled in the JARVIS sandbox")
    return _real_connect(self, address)
def _connect_ex(self, address):
    if not _local(address):
        return 111
    return _real_connect_ex(self, address)
_s.socket.connect = _connect
_s.socket.connect_ex = _connect_ex
'''
TEMPLATES = ("pytest", "unittest", "compileall", "npm_test")
_K_EXPR = re.compile(r"^[\w\s.\-\[\]:]{1,100}$")


class Sandbox:
    def __init__(self, settings: Any, hub: Any) -> None:
        self.settings = settings
        self.hub = hub
        self.root = settings.data_path("sandbox")
        self._procs: dict[str, subprocess.Popen[bytes]] = {}
        self._lock = threading.Lock()
        self._unshare = self._probe_unshare()

    # ------------------------------------------------------------------ capability report
    def _probe_unshare(self) -> bool:
        if not sys.platform.startswith("linux") or shutil.which("unshare") is None:
            return False
        try:
            return subprocess.run(["unshare", "-rn", "true"], capture_output=True, timeout=5).returncode == 0  # noqa: S603,S607
        except (OSError, subprocess.TimeoutExpired):
            return False

    def isolation(self) -> dict[str, Any]:
        if sys.platform == "win32":
            limits = "job_object"
        elif os.name == "posix":
            limits = "rlimit"
        else:
            limits = None
        return {"security_boundary": False, "working_copy": True, "scrubbed_environment": True,
                "resource_limits": limits, "process_tree_kill": True,
                "network": "blocked (Linux network namespace)" if self._unshare else
                "NOT blocked (only a Python hook the code can bypass)",
                "filesystem": "NOT isolated: the code runs with your user rights and can read your files"}

    def status(self) -> dict[str, Any]:
        iso = self.isolation()
        problem = None
        if self.settings.code_execution == "off":
            problem = ("code execution is off: no OS sandbox for untrusted code is available "
                       "(JARVIS_CODE_EXECUTION=trusted_only allows it for folders marked as your own trusted code)")
        elif iso["resource_limits"] is None:
            problem = "no resource limits available on this platform"
        elif self.settings.code_require_network_isolation and iso["network"] != "namespace":
            problem = "OS-level network isolation required but unavailable"
        return {"available": problem is None, "reason": problem, "mode": self.settings.code_execution,
                "isolation": iso, "templates": list(TEMPLATES),
                "warning": "Not isolated - only for code you trust. The code runs with your user rights.",
                "limits": {"timeout_s": self.settings.code_timeout_s, "memory_mb": self.settings.code_memory_mb,
                           "output_kb": self.settings.code_max_output_kb}, "running": len(self._procs)}

    # ------------------------------------------------------------------ commands
    def _python_for(self, project: Path) -> str:
        venvs = self.settings.data_path("sandbox-venvs")
        for candidate in (venvs / _venv_name(project), project / ".venv", project / "venv"):
            exe = candidate / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
            if exe.is_file():
                return str(exe)
        return sys.executable

    def build_command(self, template: str, project: Path, *, target: str | None, keyword: str | None) -> list[str]:
        if template not in TEMPLATES:
            raise ToolError("command_not_allowed")
        if target is not None:
            clean = target.replace("\\", "/").strip("/")
            if not clean or clean.startswith("-") or ".." in clean.split("/") or ":" in clean or \
                    not re.fullmatch(r"[\w./\-]+(::[\w\[\]\-.]+)*", clean):
                raise ToolError("invalid_test_target")
            if not (project / clean.split("::")[0]).exists():
                raise ToolError("test_target_not_found")
            target = clean
        if keyword is not None and not _K_EXPR.fullmatch(keyword):
            raise ToolError("invalid_keyword_expression")
        python = self._python_for(project)
        if template == "pytest":
            cmd = [python, "-m", "pytest", "-q", "--no-header", "-p", "no:cacheprovider", "--color=no"]
            if keyword:
                cmd += ["-k", keyword]
            if target:
                cmd.append(target)
            return cmd
        if template == "unittest":
            return [python, "-m", "unittest", "discover", "-s", target or ".", "-v"]
        if template == "compileall":
            return [python, "-m", "compileall", "-q", target or "."]
        npm = shutil.which("npm.cmd" if sys.platform == "win32" else "npm")
        if npm is None:
            raise ToolError("npm_not_installed")
        if not (project / "package.json").is_file():
            raise ToolError("no_package_json")
        return [npm, "test", "--silent"]

    def _copy(self, project: Path, dest: Path) -> int:
        total = 0

        def ignore(directory: str, names: list[str]) -> list[str]:
            nonlocal total
            skipped = []
            for name in names:
                path = os.path.join(directory, name)
                if name in COPY_SKIP or is_protected_name(name) or os.path.islink(path):
                    skipped.append(name)
                elif os.path.isfile(path):
                    total += os.path.getsize(path)
                    if total > MAX_COPY_BYTES:
                        raise ToolError("project_too_large_for_sandbox")
            return skipped

        shutil.copytree(project, dest, ignore=ignore, symlinks=False)
        return total

    def _env(self, work: Path, *, network_guard: bool) -> dict[str, str]:
        env = {k: os.environ[k] for k in SAFE_ENV if k in os.environ}
        home = work / ".home"
        home.mkdir(exist_ok=True)
        tmp = work / ".tmp"
        tmp.mkdir(exist_ok=True)
        env.update({"HOME": str(home), "USERPROFILE": str(home), "TMP": str(tmp), "TEMP": str(tmp), "TMPDIR": str(tmp),
                    "PYTHONDONTWRITEBYTECODE": "1", "PYTHONIOENCODING": "utf-8", "PIP_NO_INPUT": "1",
                    "NO_COLOR": "1", "CI": "1", "JARVIS_SANDBOX": "1"})
        if network_guard:
            guard_dir = work / ".jarvis-guard"
            guard_dir.mkdir(exist_ok=True)
            (guard_dir / "sitecustomize.py").write_text(SOCKET_GUARD, encoding="utf-8")
            env["PYTHONPATH"] = str(guard_dir)
            env.update({"HTTP_PROXY": "http://127.0.0.1:9", "HTTPS_PROXY": "http://127.0.0.1:9", "NO_PROXY": ""})
        return env

    def check_trusted(self, folder: Any) -> None:
        if not getattr(folder, "trusted_code", False):
            raise ToolError("folder_not_trusted_for_code",
                            reason="mark this folder as 'trusted code' in Settings > Folders to run its code")

    def run(self, project: Path, template: str, *, target: str | None = None, keyword: str | None = None,
            cancel: Any = None, folder: Any = None) -> dict[str, Any]:
        status = self.status()
        if not status["available"]:
            raise ToolError("code_execution_unavailable", reason=status["reason"])
        self.check_trusted(folder)
        if self.hub.stop.latched:
            raise ToolError("emergency_stop_active")
        cmd = self.build_command(template, project, target=target, keyword=keyword)
        run_id = "sbx_" + uuid.uuid4().hex[:10]
        work = self.root / run_id
        copied = self._copy(project, work / "project")
        cwd = work / "project"
        use_namespace = self._unshare
        env = self._env(work, network_guard=not use_namespace)
        argv = (["unshare", "-rn", "--"] + cmd) if use_namespace else cmd
        limit = self.settings.code_max_output_kb * 1024
        started = time.monotonic()
        kwargs: dict[str, Any] = {"cwd": str(cwd), "env": env, "stdin": subprocess.DEVNULL, "stdout": subprocess.PIPE,
                                  "stderr": subprocess.STDOUT}
        if os.name == "posix":
            kwargs["start_new_session"] = True
            kwargs["preexec_fn"] = _posix_limits(self.settings)  # includes PR_SET_PDEATHSIG on Linux
        else:
            kwargs["creationflags"] = 0x08000000 | 0x00000200  # CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP
        job = None
        try:
            proc = subprocess.Popen(argv, **kwargs)  # noqa: S603 - fixed template, argument list, no shell
        except OSError as exc:
            shutil.rmtree(work, ignore_errors=True)
            raise ToolError(f"start_failed:{type(exc).__name__}") from None
        if sys.platform == "win32":
            job = _windows_job(proc, self.settings)
            if job is None:
                proc.kill()
                shutil.rmtree(work, ignore_errors=True)
                raise ToolError("resource_limits_unavailable")
        with self._lock:
            self._procs[run_id] = proc
        from ..execution import register_process, unregister_process

        killer = _TreeKiller(proc, job)
        register_process(killer)  # cancel/timeout of the operation kills the whole tree immediately
        output = bytearray()
        truncated = timed_out = cancelled = False

        def reader() -> None:
            nonlocal truncated
            assert proc.stdout is not None
            for chunk in iter(lambda: proc.stdout.read(4096), b""):
                if len(output) < limit:
                    output.extend(chunk[: limit - len(output)])
                else:
                    truncated = True

        thread = threading.Thread(target=reader, daemon=True)
        thread.start()
        try:
            while proc.poll() is None:
                if time.monotonic() - started > self.settings.code_timeout_s:
                    timed_out = True
                    break
                if (cancel is not None and cancel.cancelled) or self.hub.stop.latched:
                    cancelled = True
                    break
                time.sleep(0.05)
        finally:
            if proc.poll() is None:
                _kill_tree(proc, job)
            thread.join(5)
            if proc.stdout is not None:
                proc.stdout.close()
            with self._lock:
                self._procs.pop(run_id, None)
            unregister_process(killer)
            shutil.rmtree(work, ignore_errors=True)
        if not timed_out and ((cancel is not None and cancel.cancelled) or self.hub.stop.latched):
            cancelled = True  # killed by STOP (possibly before the polling loop noticed)
        text = output.decode("utf-8", "replace")
        summary = _pytest_summary(text) if template == "pytest" else {}
        return {"command": [Path(cmd[0]).name, *cmd[1:]], "template": template, "exit_code": proc.returncode,
                "duration_s": round(time.monotonic() - started, 2), "timed_out": timed_out, "cancelled": cancelled,
                "output_tail": text[-6000:], "output_truncated": truncated, "summary": summary,
                "errors": parse_errors(text, limit=8), "copied_bytes": copied, "isolation": self.isolation(),
                "network_isolation": "namespace" if use_namespace else "python_socket_guard",
                "verified": not timed_out and not cancelled and proc.returncode is not None,
                "passed": proc.returncode == 0 and not timed_out and not cancelled}

    def kill_all(self) -> None:
        with self._lock:
            procs = list(self._procs.values())
        for proc in procs:
            _kill_tree(proc, None)

    # ------------------------------------------------------------------ dependencies (approval + network)
    def install_dependencies(self, project: Path, cancel: Any = None, folder: Any = None) -> dict[str, Any]:
        status = self.status()
        if not status["available"]:
            raise ToolError("code_execution_unavailable", reason=status["reason"])
        self.check_trusted(folder)  # installing runs the packages' build scripts: code execution
        reqs = sorted(project.glob("requirements*.txt"))
        if not reqs and not (project / "pyproject.toml").is_file():
            raise ToolError("no_dependency_manifest")
        venv = self.settings.data_path("sandbox-venvs") / _venv_name(project)
        steps = []
        if not (venv / ("Scripts" if sys.platform == "win32" else "bin")).exists():
            subprocess.run([sys.executable, "-m", "venv", str(venv)], check=True, timeout=300,  # noqa: S603
                           capture_output=True)
            steps.append("venv created")
        python = str(venv / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python"))
        args = [python, "-m", "pip", "install", "--disable-pip-version-check", "--no-input"]
        if reqs:
            for req in reqs[:3]:
                args += ["-r", str(req)]
        else:
            import tomllib

            data = tomllib.loads((project / "pyproject.toml").read_text("utf-8"))
            deps = list(data.get("project", {}).get("dependencies", []))[:100]
            deps += list(data.get("project", {}).get("optional-dependencies", {}).get("dev", []))[:50]
            if not deps:
                raise ToolError("no_dependencies_declared")
            args += deps
        args.append("pytest")
        proc = subprocess.run(args, capture_output=True, timeout=900, cwd=str(project), check=False)  # noqa: S603
        tail = (proc.stdout + proc.stderr).decode("utf-8", "replace")[-3000:]
        return {"venv": str(venv.name), "exit_code": proc.returncode, "output_tail": tail, "steps": steps,
                "verified": proc.returncode == 0, "note": "packages were downloaded from PyPI (network)"}


def _venv_name(project: Path) -> str:
    import hashlib

    return f"{project.name[:30]}-{hashlib.sha256(str(project.resolve()).encode()).hexdigest()[:10]}"


def _posix_limits(settings: Any) -> Any:
    def apply() -> None:
        import resource

        if sys.platform.startswith("linux"):
            try:  # first (before the memory cap): the test process dies when JARVIS dies, even on SIGKILL
                import ctypes
                import signal

                ctypes.CDLL(None).prctl(1, signal.SIGKILL)  # PR_SET_PDEATHSIG
            except (OSError, AttributeError):
                pass
        cpu = int(settings.code_timeout_s) + 5
        mem = int(settings.code_memory_mb) * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu))
        try:
            resource.setrlimit(resource.RLIMIT_AS, (mem, mem))
        except (ValueError, OSError):
            pass
        resource.setrlimit(resource.RLIMIT_FSIZE, (200 * 1024 * 1024, 200 * 1024 * 1024))
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        # (no RLIMIT_NPROC: it counts every process of the user, not only the test's children)

    return apply


class _TreeKiller:
    """Lets the operation's cancel kill the test process tree (execution.register_process)."""

    def __init__(self, proc: subprocess.Popen[bytes], job: Any) -> None:
        self.proc = proc
        self.job = job

    def kill_tree(self) -> None:
        if self.proc.poll() is None:
            _kill_tree(self.proc, self.job)

    def poll(self) -> int | None:
        return self.proc.poll()


def _kill_tree(proc: subprocess.Popen[bytes], job: Any) -> None:
    try:
        if job is not None and sys.platform == "win32":
            import ctypes

            ctypes.windll.kernel32.TerminateJobObject(job, 1)
            # a child started before the Job Object assignment is not in the job: also kill the tree by PID
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True,  # noqa: S603,S607
                           timeout=15, check=False)
        elif os.name == "posix":
            import signal

            os.killpg(proc.pid, signal.SIGKILL)
        else:
            proc.kill()
    except (OSError, ProcessLookupError):
        try:
            proc.kill()
        except OSError:
            pass
    try:
        proc.wait(5)
    except subprocess.TimeoutExpired:
        pass


def _windows_job(proc: subprocess.Popen[bytes], settings: Any) -> Any:  # pragma: no cover - Windows only
    """Job Object: memory cap, max 32 processes, CPU time, kill-on-close. Untested in the Linux workspace."""
    import ctypes
    from ctypes import wintypes

    class IO_COUNTERS(ctypes.Structure):
        _fields_ = [(n, ctypes.c_ulonglong) for n in ("ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                                                       "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

    class BASIC(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_longlong), ("PerJobUserTimeLimit", ctypes.c_longlong),
                    ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD)]

    class EXTENDED(ctypes.Structure):
        _fields_ = [("BasicLimitInformation", BASIC), ("IoInfo", IO_COUNTERS), ("ProcessMemoryLimit", ctypes.c_size_t),
                    ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                    ("PeakJobMemoryUsed", ctypes.c_size_t)]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    job = kernel32.CreateJobObjectW(None, None)
    if not job:
        return None
    info = EXTENDED()
    KILL_ON_CLOSE, JOB_MEMORY, ACTIVE_PROCESS, JOB_TIME = 0x2000, 0x200, 0x8, 0x4
    info.BasicLimitInformation.LimitFlags = KILL_ON_CLOSE | JOB_MEMORY | ACTIVE_PROCESS | JOB_TIME
    info.BasicLimitInformation.ActiveProcessLimit = 32
    info.BasicLimitInformation.PerJobUserTimeLimit = int(settings.code_timeout_s + 5) * 10_000_000
    info.JobMemoryLimit = int(settings.code_memory_mb) * 1024 * 1024
    if not kernel32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)):
        return None
    handle = kernel32.OpenProcess(0x1F0FFF, False, proc.pid)
    if not handle or not kernel32.AssignProcessToJobObject(job, handle):
        return None
    return job


def _pytest_summary(text: str) -> dict[str, Any]:
    counts = {}
    line = next((ln for ln in reversed(text.splitlines()) if re.search(r"\d+ (passed|failed|error)", ln)), "")
    for number, word in re.findall(r"(\d+) (passed|failed|errors?|skipped|xfailed|xpassed|warnings?)", line):
        counts[word.rstrip("s") if word.startswith(("error", "warning")) else word] = int(number)
    failed = re.findall(r"^FAILED ([^\s]+)", text, re.MULTILINE)[:20]
    return {"counts": counts, "failed_tests": failed, "line": line.strip("= ")[:200]}


def temp_dir() -> str:
    return tempfile.gettempdir()
