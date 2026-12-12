"""0.6.1 Windows diagnostics, guided repair, crash reports and the VS Code debug package.

The Windows-only probes (CIM, audio endpoints, registry, execution policy, Defender) run against canned outputs of
a simulated Windows environment - they have NOT run on Windows. The portable checks run for real here.
"""

from __future__ import annotations

import json
import socket
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app import doctor
from app.config import Settings
from app.crash import build_report, write_report
from app.doctor import FAIL, OK, SKIP, WARN, Env, plan, render_plan, repair, run_checks
from app.main import create_app
from tests.conftest import BASE_URL, LOOPBACK_CLIENT, FakeClock

ROOT = Path(__file__).resolve().parent.parent
PLANTED_KEY = "AIzaSyD-planted-doctor-key-0123456789ab"


def by_id(checks: list[Any]) -> dict[str, Any]:
    return {c.id: c for c in checks}


class FakeRunner:
    """Answers commands from a table of (substring -> (rc, out, err)); records every call."""

    def __init__(self, table: dict[str, tuple[int, str, str]] | None = None) -> None:
        self.table = table or {}
        self.calls: list[list[str]] = []

    def __call__(self, argv: list[str], timeout: float = 20.0) -> tuple[int, str, str]:
        self.calls.append(argv)
        joined = " ".join(argv)
        for needle, answer in self.table.items():
            if needle in joined:
                return answer
        return 127, "", "not found"


class FakeReg:
    HKEY_LOCAL_MACHINE = "HKLM"
    HKEY_CURRENT_USER = "HKCU"

    def __init__(self, values: dict[tuple[str, str, str], Any]) -> None:
        self.values = values

    def OpenKey(self, hive: str, key: str) -> Any:  # noqa: N802 - winreg API
        reg = self

        class Handle:
            def __enter__(self) -> tuple[str, str]:
                return (hive, key)

            def __exit__(self, *a: Any) -> None:
                return None

        if not any(h == hive and k == key for h, k, _ in reg.values):
            raise OSError("no key")
        return Handle()

    def QueryValueEx(self, handle: tuple[str, str], name: str) -> tuple[Any, int]:  # noqa: N802
        try:
            return self.values[(handle[0], handle[1], name)], 1
        except KeyError:
            raise OSError("no value") from None


def project_copy(tmp_path: Path) -> Path:
    root = tmp_path / "jarvis"
    root.mkdir()
    for name in ("pyproject.toml", "constraints.txt"):
        (root / name).write_text((ROOT / name).read_text("utf-8"), encoding="utf-8")
    return root


# ------------------------------------------------------------------ real run here
def test_real_run_on_this_machine_is_complete_and_serializable() -> None:
    checks = run_checks(Env())
    ids = {c.id for c in checks}
    for expected in ("python.version", "python.venv", "packages.core", "packages.pins", "imports.core",
                     "settings.valid", "paths.writable", "port", "processes.jarvis", "database", "hardware.system",
                     "components.tesseract", "history.crashes"):
        assert expected in ids, expected
    assert by_id(checks)["imports.core"].status == OK
    json.dumps([c.__dict__ for c in checks], default=str)
    assert "failed" in doctor.render(checks)


# ------------------------------------------------------------------ simulated Windows
POWERSHELL = {
    "Win32_VideoController": (0, json.dumps([{"Name": "Intel(R) UHD Graphics 620", "DriverVersion": "31.0.101.2111",
                                               "DriverDate": "2022", "Status": "OK"},
                                              {"Name": "Basic Display Adapter", "DriverVersion": "10.0",
                                               "Status": "Error"}]), ""),
    "AudioEndpoint": (0, json.dumps([
        {"FriendlyName": "Microphone Array (Realtek)", "Status": "OK",
         "InstanceId": "SWD\\MMDEVAPI\\{0.0.1.00000000}.{abc}"},
        {"FriendlyName": "Speakers (Realtek)", "Status": "OK", "InstanceId": "SWD\\MMDEVAPI\\{0.0.0.00000000}.{def}"},
        {"FriendlyName": "Headset (Bluetooth)", "Status": "Unknown",
         "InstanceId": "SWD\\MMDEVAPI\\{0.0.0.00000000}.{ghi}"}]), ""),
    "Get-ExecutionPolicy": (0, json.dumps([{"Scope": "MachinePolicy", "Policy": "AllSigned"},
                                           {"Scope": "CurrentUser", "Policy": "RemoteSigned"}]), ""),
    "Get-MpPreference": (0, json.dumps({"EnableControlledFolderAccess": 1}), ""),
}
MIC = r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone"


def windows_env(tmp_path: Path, **kw: Any) -> Env:
    reg = FakeReg({("HKLM", MIC, "Value"): "Allow", ("HKCU", MIC, "Value"): "Allow",
                   ("HKCU", MIC + r"\NonPackaged", "Value"): "Deny",
                   ("HKLM", r"SYSTEM\CurrentControlSet\Control\FileSystem", "LongPathsEnabled"): 0})
    return Env(root=project_copy(tmp_path), runner=FakeRunner(dict(POWERSHELL)), windows=True, winreg=reg,
               env={"LOCALAPPDATA": str(tmp_path)}, **kw)


def test_simulated_windows_hardware_audio_privacy_and_policy(tmp_path: Path) -> None:
    env = windows_env(tmp_path)
    checks = by_id(doctor.check_hardware(env) + doctor.check_windows(env))
    assert checks["hardware.gpu"].status == WARN and "Basic Display Adapter" in checks["hardware.gpu"].detail
    assert "31.0.101.2111" in checks["hardware.gpu"].detail
    assert checks["hardware.microphone"].status == OK and checks["hardware.microphone"].data["count"] == 1
    assert checks["hardware.speaker"].data["count"] == 2
    privacy = checks["windows.mic_privacy"]
    assert privacy.status == FAIL and "desktop apps" in privacy.detail and privacy.fixes == ["open_mic_privacy"]
    assert checks["windows.execution_policy"].status == WARN and "AllSigned" in checks["windows.execution_policy"].detail
    assert checks["windows.controlled_folders"].status == WARN
    actions = plan(list(checks.values()), env)
    opener = next(a for a in actions if a.id == "open_mic_privacy")
    assert opener.changes[0].argv == ["explorer.exe", "ms-settings:privacy-microphone"]


def test_no_microphone_and_failed_queries_are_reported_honestly(tmp_path: Path) -> None:
    env = windows_env(tmp_path)
    env.runner = FakeRunner({"AudioEndpoint": (0, json.dumps([{"FriendlyName": "Speakers", "Status": "OK",
                                                               "InstanceId": "{0.0.0.00000000}.x"}]), "")})
    checks = by_id(doctor.check_hardware(env))
    assert checks["hardware.microphone"].status == WARN and checks["hardware.microphone"].detail == "none"
    assert checks["hardware.gpu"].status == SKIP  # the CIM query "failed": not guessed


def test_dll_failure_points_to_the_visual_cpp_runtime(tmp_path: Path) -> None:
    probe = {name: "ok" for name in doctor.CORE_IMPORTS}
    probe["onnxruntime"] = "error: ImportError: DLL load failed while importing onnxruntime_pybind11_state"
    env = Env(root=project_copy(tmp_path), runner=FakeRunner({"importlib": (0, json.dumps(probe), "")}),
              windows=True, winreg=FakeReg({}))
    checks = by_id(doctor.check_imports(env))
    assert checks["imports.optional"].status == WARN and "vc_redist" in checks["imports.optional"].fixes
    action = next(a for a in plan(list(checks.values()), env) if a.id == "vc_redist")
    assert action.automatic is False
    assert repair(env, [action], yes=True, ask=lambda q: True)[0]["result"] == "instructions shown"


# ------------------------------------------------------------------ repair with previews
def test_broken_venv_plan_previews_everything_and_changes_nothing(tmp_path: Path) -> None:
    root = project_copy(tmp_path)
    (root / ".venv" / "bin").mkdir(parents=True)
    (root / ".venv" / "bin" / "python").write_text("", encoding="utf-8")
    (root / ".venv" / "pyvenv.cfg").write_text("home = /nonexistent/python3.12\n", encoding="utf-8")
    env = Env(root=root, runner=FakeRunner(), windows=False)
    venv = by_id(doctor.check_python(env))["python.venv"]
    assert venv.status == FAIL and "broken" in venv.detail
    actions = plan([venv], env)
    text = render_plan(actions)
    assert "nothing has been changed" in text and ".venv.broken-" in text
    assert f"{root / '.venv'}" in text and "constraints.txt" in text  # absolute paths: works from any folder
    assert (root / ".venv").is_dir() and not list(root.glob(".venv.broken-*"))
    assert env.runner.calls == []


def test_port_conflict_repair_edits_env_with_backup(tmp_path: Path) -> None:
    root = project_copy(tmp_path)
    (root / ".env").write_text("JARVIS_PROVIDER=gemini\n", encoding="utf-8")
    holder = socket.socket()
    holder.bind(("127.0.0.1", 0))
    holder.listen(1)
    port = holder.getsockname()[1]
    try:
        env = Env(root=root, runner=FakeRunner(), windows=False, psutil=False, env={"JARVIS_PORT": str(port)})
        check = doctor.check_port(env)[0]
        assert check.status == FAIL and check.fixes == ["change_port"]
        actions = plan([check], env)
        assert f"JARVIS_PORT={port}" in render_plan(actions)
        log = repair(env, actions, yes=True, ask=lambda q: True)
    finally:
        holder.close()
    text = (root / ".env").read_text("utf-8")
    assert "JARVIS_PROVIDER=gemini" in text and "JARVIS_PORT=" in text and f"JARVIS_PORT={port}\n" not in text
    assert list(root.glob(".env.bak-*")) and all("error" not in e for e in log)
    assert list((root / "data").glob("repair-log-*.json"))


def test_invalid_env_values_are_masked_in_the_plan_and_disabled_on_apply(tmp_path: Path) -> None:
    root = project_copy(tmp_path)
    (root / ".env").write_text(f"JARVIS_GEMINI_API_KEY={PLANTED_KEY}\nJARVIS_PORT=notaport\nJARVIS_PROFILE=light\n",
                               encoding="utf-8")
    env = Env(root=root, runner=FakeRunner(), windows=False, settings_error=["JARVIS_PORT"])
    checks = doctor.check_settings(env)
    assert checks[0].status == FAIL and checks[0].fixes == ["fix_env"]
    actions = plan(checks, env)
    text = render_plan(actions)
    assert "JARVIS_PORT=<value hidden>" in text and "notaport" not in text and PLANTED_KEY not in text
    repair(env, actions, yes=True, ask=lambda q: True)
    lines = (root / ".env").read_text("utf-8").splitlines()
    assert "# disabled by doctor: JARVIS_PORT=notaport" in lines
    assert f"JARVIS_GEMINI_API_KEY={PLANTED_KEY}" in lines and "JARVIS_PROFILE=light" in lines
    assert (next(root.glob(".env.bak-*"))).read_text("utf-8").count("notaport") == 1


def test_stopping_a_process_always_asks_even_with_yes(tmp_path: Path) -> None:
    terminated: list[int] = []

    class FakePsutil:
        class Process:
            def __init__(self, pid: int) -> None:
                self.pid = pid

            def terminate(self) -> None:
                terminated.append(self.pid)

    env = Env(root=project_copy(tmp_path), runner=FakeRunner(), windows=False, psutil=FakePsutil)
    check = doctor.Check("processes.workers", "system", "workers", WARN, "2 left over", data={"orphans": [4242, 4343]},
                         fixes=["stop_orphan_workers"])
    log = repair(env, plan([check], env), yes=True, ask=lambda q: False)
    assert terminated == [] and {e["result"] for e in log} == {"skipped by you"}
    repair(env, plan([check], env), yes=True, ask=lambda q: "4343" in q)
    assert terminated == [4343]


# ------------------------------------------------------------------ crash reports
def test_crash_report_is_redacted_and_points_to_relative_lines(tmp_path: Path) -> None:
    settings = Settings(_env_file=None, db_path=tmp_path / "data" / "jarvis.db", gemini_api_key=PLANTED_KEY)
    home = str(Path.home())
    try:
        raise RuntimeError(f"upload failed for owner@example.com with key {PLANTED_KEY} from {home}\\file.txt "
                           "via 10.20.30.40")
    except RuntimeError as exc:
        path = write_report(type(exc), exc, exc.__traceback__, where="test", settings=settings)
    data = json.loads(path.read_text("utf-8"))
    text = json.dumps(data)
    for leaked in (PLANTED_KEY, "owner@example.com", "10.20.30.40", home):
        assert leaked not in text, leaked
    assert data["frames"][-1]["file"] == "tests/test_v61_doctor.py" and data["frames"][-1]["line"] > 0
    assert data["type"] == "RuntimeError" and data["where"] == "test"


def test_unhandled_http_error_writes_a_crash_report(tmp_path: Path) -> None:
    settings = Settings(_env_file=None, db_path=tmp_path / "data" / "jarvis.db", gemini_api_key=PLANTED_KEY)
    app = create_app(settings, clock=FakeClock())

    def boom() -> None:
        raise ValueError(f"secret {PLANTED_KEY} in handler")

    app.add_api_route("/api/test-boom", boom, methods=["GET"])
    client = TestClient(app, base_url=BASE_URL, client=LOOPBACK_CLIENT, raise_server_exceptions=False)
    client.get("/")
    response = client.get("/api/test-boom")
    assert response.status_code == 500 and "crash report crash-" in response.json()["error"]["detail"]
    reports = list((tmp_path / "data" / "crash").glob("crash-*.json"))
    assert len(reports) == 1
    data = json.loads(reports[0].read_text("utf-8"))
    assert data["where"] == "http GET /api/test-boom" and PLANTED_KEY not in json.dumps(data)


def test_thread_crash_in_a_real_process_is_recorded(tmp_path: Path) -> None:
    code = (
        "import threading, sys\n"
        "from pathlib import Path\n"
        "from app.config import Settings\n"
        "from app.crash import install\n"
        f"install(Settings(_env_file=None, data_dir=Path({str(tmp_path)!r})))\n"
        "t = threading.Thread(target=lambda: 1 / 0, name='worker-x'); t.start(); t.join()\n"
    )
    subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, timeout=60)
    reports = list((tmp_path / "crash").glob("crash-*.json"))
    assert len(reports) == 1
    data = json.loads(reports[0].read_text("utf-8"))
    assert data["where"] == "thread:worker-x" and data["type"] == "ZeroDivisionError"
    assert (tmp_path / "crash" / "fault.log").exists()


def test_build_report_never_fails_when_redaction_breaks(monkeypatch: pytest.MonkeyPatch) -> None:
    import app.crash as crash

    monkeypatch.setattr(crash, "_sanitizer", lambda settings: (_ for _ in ()).throw(RuntimeError("broken")))
    try:
        raise KeyError("private text")
    except KeyError as exc:
        report = build_report(type(exc), exc, exc.__traceback__, where="x")
    assert report["message"].startswith("[message dropped")


# ------------------------------------------------------------------ export package for VS Code
def test_export_package_is_sanitized_and_ready_for_vscode(tmp_path: Path) -> None:
    root = project_copy(tmp_path)
    settings = Settings(_env_file=None, db_path=root / "data" / "jarvis.db", gemini_api_key=PLANTED_KEY)
    try:
        raise OSError(f"cannot open C:\\Users\\someone\\x with {PLANTED_KEY}")
    except OSError as exc:
        write_report(type(exc), exc, exc.__traceback__, where="test", settings=settings)
    logs = root / "data" / "logs"
    logs.mkdir(parents=True)
    (logs / "jarvis-1.err.log").write_text(f"Traceback\nkey={PLANTED_KEY} mail=a.b@example.org\n", encoding="utf-8")
    env = Env(root=root, runner=FakeRunner({"pip freeze": (0, f"fastapi==0.1\n-e {root}\n", "")}), windows=False,
              settings=settings)
    checks = run_checks(env)
    path = doctor.export(env, checks)
    with zipfile.ZipFile(path) as zf:
        names = set(zf.namelist())
        content = "\n".join(zf.read(n).decode("utf-8", errors="replace") for n in names)
        launch = json.loads(zf.read(".vscode/launch.json"))
    assert {"report.json", "report.md", "repair-plan.txt", "README_VSCODE.md", ".vscode/launch.json",
            ".vscode/tasks.json", "pip-freeze.txt", "logs/jarvis-1.err.log"} <= names
    assert any(n.startswith("crash/crash-") for n in names)
    assert PLANTED_KEY not in content and "a.b@example.org" not in content and str(root) not in content
    with zipfile.ZipFile(path) as zf:
        assert zf.read("pip-freeze.txt").decode().splitlines()[-1] == "-e <JARVIS>"  # replaced, not mangled
    assert launch["configurations"][0]["module"] == "app"
