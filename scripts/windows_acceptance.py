"""Windows acceptance checks for JARVIS 0.4 (run on the owner's Windows laptop).

    .venv\\Scripts\\python scripts\\windows_acceptance.py            # interactive, asks before every action
    .venv\\Scripts\\python scripts\\windows_acceptance.py --readonly # only observes (no typing, no launching)
    python scripts/windows_acceptance.py --simulate                 # dry run with the simulated backend

It exercises the REAL Windows integrations that cannot be tested in the Linux build workspace: window
enumeration, UI Automation, menus, dialogs, keyboard input into Notepad, clipboard, volume, screenshots + OCR,
the STOP overlay, the sandbox on Windows and the Edge browser channel. Every step that acts on the desktop asks
first. Results are written to data/windows-acceptance-<timestamp>.md - send that file back.

Nothing here sends data anywhere; the browser step only opens a local data: page.
"""

from __future__ import annotations

import argparse
import os
import platform
import subprocess
import sys
import tempfile
import time
import traceback
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

PASS, FAIL, SKIP = "PASS", "FAIL", "SKIP"


class Checks:
    def __init__(self, ask: Callable[[str], bool], readonly: bool, simulate: bool) -> None:
        self.ask = ask
        self.readonly = readonly
        self.simulate = simulate
        self.rows: list[tuple[str, str, str, str]] = []  # (id, title, status, detail)
        self.backend: Any = None
        self.notepad: Any = None

    def run(self, cid: str, title: str, fn: Callable[[], tuple[str, str]], *, acts: bool = False) -> None:
        if acts and self.readonly:
            self.rows.append((cid, title, SKIP, "read-only mode"))
            return
        if acts and not self.ask(f"[{cid}] {title} - this acts on your desktop. Continue?"):
            self.rows.append((cid, title, SKIP, "skipped by you"))
            return
        try:
            status, detail = fn()
        except Exception as exc:  # noqa: BLE001 - report every failure, keep going
            status, detail = FAIL, f"{type(exc).__name__}: {exc}"[:400]
            if os.environ.get("JARVIS_ACCEPTANCE_DEBUG"):
                traceback.print_exc()
        self.rows.append((cid, title, status, detail))
        print(f"[{status:4}] {cid} {title} - {detail}")

    def report(self, path: Path) -> Path:
        lines = [f"# JARVIS Windows acceptance - {datetime.now().isoformat(timespec='seconds')}", "",
                 f"- Python {platform.python_version()} on {platform.platform()}",
                 f"- mode: {'SIMULATED (not a Windows verification)' if self.simulate else 'real'}"
                 + (", read-only" if self.readonly else ""), "",
                 "| ID | Check | Result | Detail |", "|---|---|---|---|"]
        for cid, title, status, detail in self.rows:
            lines.append(f"| {cid} | {title} | {status} | {detail.replace('|', '/')} |")
        counts = {s: sum(1 for r in self.rows if r[2] == s) for s in (PASS, FAIL, SKIP)}
        lines += ["", f"Totals: {counts[PASS]} passed, {counts[FAIL]} failed, {counts[SKIP]} skipped."]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return path


def main(argv: list[str] | None = None, *, ask: Callable[[str], bool] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--readonly", action="store_true", help="only observe; never type, click or launch")
    parser.add_argument("--simulate", action="store_true", help="use the simulated backend (dry run, any OS)")
    parser.add_argument("--out", default=None, help="report path (default data/windows-acceptance-*.md)")
    args = parser.parse_args(argv)
    if not args.simulate and sys.platform != "win32":
        print("This script checks the real Windows integrations. On other systems use --simulate.")
        return 2
    if ask is None:
        def ask(prompt: str) -> bool:  # noqa: E306
            return input(f"{prompt} [y/N] ").strip().lower() in ("y", "yes", "j", "ja", "نعم")
    c = Checks(ask, args.readonly, args.simulate)

    from app.config import Settings

    settings = Settings()

    # ------------------------------------------------------------------ environment
    def env_check() -> tuple[str, str]:
        found = []
        for module in ("pywinauto", "pycaw", "playwright", "fastembed", "winrt"):
            try:
                __import__(module)
                found.append(f"{module}:yes")
            except ImportError:
                found.append(f"{module}:no")
        return PASS, ", ".join(found)

    c.run("W-01", "Python packages for Windows features", env_check)

    def tesseract() -> tuple[str, str]:
        from app.files.ocr import ocr_status

        status = ocr_status(settings)
        ok = bool(status.get("available"))
        langs = status.get("languages") or []
        missing = [x for x in ("eng", "deu", "ara") if x not in langs]
        if not ok:
            return FAIL, "no OCR engine (install Tesseract with German + Arabic, see docs/WINDOWS_SETUP.md)"
        return (PASS if not missing else FAIL), f"{status.get('engine')} languages={','.join(langs)}" + (
            f" missing={','.join(missing)}" if missing else "")

    c.run("W-02", "OCR engine and languages (eng, deu, ara)", tesseract)

    # ------------------------------------------------------------------ desktop backend (observing)
    def backend() -> tuple[str, str]:
        if args.simulate:
            from app.desktop.mock import MockDesktop

            c.backend = MockDesktop()
        else:
            from app.desktop.windows import WindowsDesktop

            c.backend = WindowsDesktop()
        windows = c.backend.list_windows()
        fg = c.backend.foreground()
        return (PASS if windows else FAIL), f"{len(windows)} windows; foreground: {fg.title if fg else None!r}"

    c.run("W-03", "List windows and the active window", backend)

    def uia() -> tuple[str, str]:
        fg = c.backend.foreground()
        if fg is None:
            return FAIL, "no foreground window"
        elements = c.backend.ui_elements(fg.handle, limit=50)
        return (PASS if elements else FAIL), f"{len(elements)} UI Automation elements in {fg.title!r}"

    c.run("W-04", "UI Automation tree of the active window", uia)

    def dialogs() -> tuple[str, str]:
        found = c.backend.dialogs()
        return PASS, f"{len(found)} dialog(s): " + ", ".join(repr(d.get('title')) for d in found[:5])

    c.run("W-05", "Detect open dialogs / message boxes (read-only)", dialogs)

    # ------------------------------------------------------------------ desktop actions (each asks first)
    def launch_notepad() -> tuple[str, str]:
        before = {w.handle for w in c.backend.list_windows()}
        exe = "notepad.exe" if not args.simulate else "C:/Mock/notepad.exe"
        c.backend.launch([exe])
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            for w in c.backend.list_windows():
                if w.handle not in before and w.process.lower() == "notepad.exe":
                    c.notepad = w
                    return PASS, f"window appeared: {w.title!r}"
            time.sleep(0.3)
        return FAIL, "Notepad window did not appear within 15 s"

    c.run("W-06", "Launch Notepad and verify its window", launch_notepad, acts=True)

    def menus() -> tuple[str, str]:
        if c.notepad is None:
            return SKIP, "Notepad not started"
        top = c.backend.menu_items(c.notepad.handle, [])
        sub = c.backend.menu_items(c.notepad.handle, [top[0].name]) if top else []
        return (PASS if top else FAIL), f"menu bar: {[e.name for e in top][:6]}; first menu: {[e.name for e in sub][:6]}"

    c.run("W-07", "Read the menu bar and open the first menu (UI Automation)", menus, acts=True)

    def typing() -> tuple[str, str]:
        if c.notepad is None:
            return SKIP, "Notepad not started"
        c.backend.focus(c.notepad.handle)
        time.sleep(0.3)
        sample = "JARVIS Test äöü ß مرحبا"
        c.backend.type_text(sample)
        time.sleep(0.5)
        values = [e.value or "" for e in c.backend.ui_elements(c.notepad.handle, limit=80)]
        ok = any(sample in v for v in values)
        return (PASS if ok else FAIL), "typed text found via UI Automation" if ok else f"not found in {values[:3]}"

    c.run("W-08", "Type Unicode text (DE + AR) into Notepad and read it back", typing, acts=True)

    def window_state() -> tuple[str, str]:
        if c.notepad is None:
            return SKIP, "Notepad not started"
        c.backend.set_state(c.notepad.handle, "minimize")
        time.sleep(0.4)
        minimized = next((w.minimized for w in c.backend.list_windows() if w.handle == c.notepad.handle), None)
        c.backend.set_state(c.notepad.handle, "restore")
        return (PASS if minimized else FAIL), f"minimized={minimized}, restored"

    c.run("W-09", "Minimize and restore the Notepad window", window_state, acts=True)

    def clipboard() -> tuple[str, str]:
        previous = c.backend.clipboard_get()
        c.backend.clipboard_set("JARVIS clipboard test")
        value = c.backend.clipboard_get()
        c.backend.clipboard_set(previous)
        return (PASS if value == "JARVIS clipboard test" else FAIL), "write + read + restore"

    c.run("W-10", "Clipboard write/read (your clipboard is restored)", clipboard, acts=True)

    def volume() -> tuple[str, str]:
        before = c.backend.volume("up")
        after = c.backend.volume("down")
        return PASS, f"up -> {before}, down -> {after}"

    c.run("W-11", "Volume up then down", volume, acts=True)

    def screenshot() -> tuple[str, str]:
        if args.simulate:
            return SKIP, "no screen in simulation"
        from app.files.ocr import get_ocr
        from app.vision.screen import default_capture

        fg = c.backend.foreground()
        image = default_capture(fg.rect if fg else None)
        ocr = get_ocr(settings)
        if ocr is None:
            return FAIL, f"captured {image.size}, no OCR engine"
        result = ocr.recognize(image, settings.ocr_languages)
        return (PASS if result.text.strip() else FAIL), f"captured {image.size}; OCR {len(result.text)} chars"

    c.run("W-12", "Screenshot of the active window + local OCR (stays on this PC)", screenshot, acts=True)

    def overlay() -> tuple[str, str]:
        if args.simulate:
            return SKIP, "no screen in simulation"
        proc = subprocess.Popen([sys.executable, "-m", "app.desktop.overlay", "JARVIS acceptance test"], cwd=ROOT)
        time.sleep(4)
        seen = c.ask("Do you see the red 'STOP' bar at the top of the screen? (press STOP on it now, then answer)")
        try:
            code = proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            code = None
        return (PASS if seen and code == 3 else FAIL), f"visible={seen}, exit code after STOP={code} (expected 3)"

    c.run("W-13", "STOP overlay window is visible and stops", overlay, acts=True)

    # ------------------------------------------------------------------ sandbox and browser
    def sandbox() -> tuple[str, str]:
        """0.5 (AUDIT-003): off by default; 'trusted_only' runs tests of a folder marked as trusted code in a copy
        with limits (Job Object on Windows). It is NOT isolated - the check reports that, it does not hide it."""
        from app.db import Database
        from app.hub import build_hub
        from app.util import utc_now

        with tempfile.TemporaryDirectory() as tmp:
            default = Settings(_env_file=None, db_path=Path(tmp) / "a" / "jarvis.db", desktop_backend="off")
            db = Database(default.resolved_db_path)
            db.migrate()
            off = build_hub(default, db, utc_now).sandbox.status()
            if off["available"]:
                return FAIL, "code execution is available without opting in"
            local = Settings(_env_file=None, db_path=Path(tmp) / "b" / "jarvis.db", desktop_backend="off",
                             code_execution="trusted_only")
            db2 = Database(local.resolved_db_path)
            db2.migrate()
            hub = build_hub(local, db2, utc_now)
            project = Path(tmp) / "proj"
            project.mkdir()
            (project / "test_ok.py").write_text("def test_ok():\n    assert 1 + 1 == 2\n", encoding="utf-8")
            folder = hub.folders.add(path=str(project), label="proj", access="read", external_ai=False)
            folder = hub.folders.update(folder.id, trusted_code=True)
            result = hub.sandbox.run(project, "pytest", folder=folder)
            iso = hub.sandbox.isolation()
        ok = bool(result.get("passed")) and iso.get("security_boundary") is False and bool(iso.get("resource_limits"))
        return (PASS if ok else FAIL), (f"off by default; trusted-only run exit={result.get('exit_code')} "
                                        f"limits={iso.get('resource_limits')} network={iso.get('network')} "
                                        f"(not a security boundary)")

    c.run("W-14", "Code execution: off by default; trusted-only test run in a copy with a Job Object", sandbox,
          acts=True)

    def browser() -> tuple[str, str]:
        if args.simulate:
            return SKIP, "no browser in simulation"
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw, tempfile.TemporaryDirectory() as profile:
            ctx = pw.chromium.launch_persistent_context(profile, channel=settings.browser_channel or "msedge",
                                                        headless=False)
            page = ctx.new_page()
            page.goto("data:text/html,<h1>JARVIS browser test</h1>")
            title = page.inner_text("h1")
            ctx.close()
        return (PASS if title == "JARVIS browser test" else FAIL), "Edge channel with a separate temporary profile"

    c.run("W-15", "Controlled browser (Edge channel, separate profile)", browser, acts=True)

    def performance() -> tuple[str, str]:
        """0.5: light-profile resource use measured on THIS computer (scripts/measure.py)."""
        import json
        import subprocess

        with tempfile.TemporaryDirectory() as tmp:
            out_file = Path(tmp) / "m.json"
            proc = subprocess.run([sys.executable, str(ROOT / "scripts" / "measure.py"), "--docs", "100", "--out",
                                   str(out_file)], capture_output=True, text=True, timeout=600)
            if proc.returncode != 0 or not out_file.exists():
                return FAIL, (proc.stderr or proc.stdout)[-300:]
            m = json.loads(out_file.read_text("utf-8"))
        detail = (f"startup {m['startup_s']} s, idle {m['rss_idle_mb']} MB, 100 docs indexed in {m['index_s']} s, "
                  f"search median {m['search_ms_median']} ms, parsing worker {m['isolated_worker_rss_mb']} MB")
        ok = m["startup_s"] < 15 and m["rss_idle_mb"] < 300
        return (PASS if ok else FAIL), detail

    c.run("W-16", "Light mode: startup, memory, indexing and search speed on this computer", performance)

    # ------------------------------------------------------------------ 0.6 (first real Windows run of these paths)
    def hardware() -> tuple[str, str]:
        from app.hardware import HardwareDetector

        prof = HardwareDetector(settings).profile(refresh=True)
        cpu, mem = prof["cpu"], prof["memory"]
        val = lambda item: item.get("value") or {}  # noqa: E731
        gpus = val(prof["gpus"]) if isinstance(val(prof["gpus"]), list) else []
        detail = (f"CPU {val(cpu).get('model')} ({val(cpu).get('physical_cores')}/{val(cpu).get('logical_cores')}), "
                  f"RAM {round((val(mem).get('total_mb') or 0) / 1024, 1)} GB, GPUs {[g.get('name') for g in gpus]}, "
                  f"CUDA {prof['cuda']['status']}, displays {prof['displays']['status']}, power {prof['power']['status']}"
                  " - compare with Task Manager")
        ok = cpu["status"] == "detected" and mem["status"] == "detected"
        return (PASS if ok else FAIL), detail

    c.run("W-17", "Hardware profile (CPU, RAM, GPU, CUDA, displays, power)", hardware)

    def monitors() -> tuple[str, str]:
        if os.name != "nt" and "monitors" != "wake_cost":
            return SKIP, "Windows only"
        import ctypes

        from app.hardware import HardwareDetector

        shown = HardwareDetector(settings).profile(refresh=True)["displays"]
        items = shown.get("value") or []
        count = ctypes.windll.user32.GetSystemMetrics(80) if os.name == "nt" else -1  # SM_CMONITORS
        sizes = ", ".join("{}x{} dpi {}".format(d.get("width"), d.get("height"), d.get("dpi")) for d in items)
        detail = f"{len(items)} detected ({sizes}), Windows says {count}"
        return (PASS if items and len(items) == count else FAIL), detail

    c.run("W-18", "Monitors for screen capture match Windows (count, size, DPI)", monitors)

    def sapi() -> tuple[str, str]:
        if os.name != "nt" and "sapi" != "wake_cost":
            return SKIP, "Windows only"
        from app.voice.tts import WindowsSapiTTS

        sizes = {}
        for lang, text in (("de", "Hallo, ich bin JARVIS."), ("en", "Hello, I am JARVIS."), ("ar", "مرحبا، أنا جارفيس.")):
            try:
                sizes[lang] = len(WindowsSapiTTS().synth(text, lang))
            except Exception as exc:  # noqa: BLE001
                sizes[lang] = f"failed ({exc})"
        ok = all(isinstance(v, int) and v > 1000 for k, v in sizes.items() if k in ("de", "en"))
        return (PASS if ok else FAIL), f"WAV bytes per language: {sizes} (Arabic needs an Arabic voice installed)"

    c.run("W-19", "Windows speech output (System.Speech, nothing is played)", sapi)

    def hotkeys() -> tuple[str, str]:
        if os.name != "nt" and "hotkeys" != "wake_cost":
            return SKIP, "Windows only"
        from app.desktop.shell import Hotkeys

        class NoActions:
            def run(self, *_a: Any) -> None:
                return None

        hk = Hotkeys(NoActions(), "ctrl+alt+shift+f12=quick")  # an unusual combination, released again
        status = hk.start()
        time.sleep(0.3)
        hk.stop()
        binding = status["bindings"][0]
        return (PASS if binding["status"] in ("registered", "taken") else FAIL), str(binding)

    c.run("W-20", "Global hotkey can be registered (Ctrl+Alt+Shift+F12, released again)", hotkeys)

    def tray() -> tuple[str, str]:
        if os.name != "nt" and "tray" != "wake_cost":
            return SKIP, "Windows only"
        from app.desktop.shell import Item, pystray_factory, tray_image

        make = pystray_factory()
        if isinstance(make, str):
            return SKIP, make
        state = {"stopped": False, "muted": False}
        icon = make("JARVIS acceptance test", tray_image(state), [Item("JARVIS acceptance test", None)], lambda _i: None)
        icon.run_detached()
        seen = c.ask("A JARVIS icon should now be in the notification area (near the clock, maybe under ^). "
                        "Do you see it?")
        icon.stop()
        return (PASS if seen else FAIL), "owner confirmed" if seen else "owner did not see it"

    c.run("W-21", "Tray icon appears in the notification area", tray, acts=True)

    def wake_cost() -> tuple[str, str]:
        if os.name != "nt" and "wake_cost" != "wake_cost":
            return SKIP, "Windows only"
        from app.voice.wakeword import WakeWordDetector, model_dir, verify_models

        folder = model_dir(settings)
        problem = verify_models(folder)
        if problem:
            return SKIP, f"wake-word models not installed ({problem}) - install.ps1 -HandsFree"
        import numpy as np

        det = WakeWordDetector(folder, threads=1)
        audio = np.random.default_rng(1).normal(0, 300, 16000 * 10).astype(np.int16).tobytes()
        start = time.process_time()
        top = 0.0
        for i in range(0, len(audio), 2560):
            top = max(top, max(det.process(audio[i:i + 2560]).values(), default=0.0))
        per_s = (time.process_time() - start) / 10 * 1000
        return (PASS if per_s < 150 and top < 0.5 else FAIL), f"{per_s:.0f} ms CPU per second of audio, noise score {top:.3f}"

    c.run("W-22", "Wake word on this CPU (cost per second of audio, no false trigger on noise)", wake_cost)

    out = Path(args.out) if args.out else settings.data_path() / f"windows-acceptance-{datetime.now():%Y%m%d-%H%M%S}.md"
    path = c.report(out)
    print(f"\nReport: {path}")
    if c.notepad is not None and not args.simulate:
        print("Notepad stays open with the test text - close it yourself (choose 'Don't save').")
    return 1 if any(r[2] == FAIL for r in c.rows) else 0


if __name__ == "__main__":
    raise SystemExit(main())
