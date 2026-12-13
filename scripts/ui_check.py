"""Browser check of the 0.4 dashboard, the 0.5 setup wizard and the 0.6 hands-free voice pipeline (headless Chrome
via Playwright) with a scripted model.

    python scripts/ui_check.py [--screenshots docs/screenshots]

Starts JARVIS on a free local port with SCRIPTED model responses (no AI service), then drives the real UI:
approval card -> confirm -> the task continues by itself; timeline with plan and report (download link);
pause at a limit -> Continue; per-tool rules; folder watch toggle; Arabic RTL; mobile width; no console errors.
This checks the UI wiring, not model quality.
"""

from __future__ import annotations

import argparse
import shutil
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.config import Settings  # noqa: E402
from app.main import create_app  # noqa: E402
from app.providers.base import ProviderRequest, ProviderResponse, ToolCall  # noqa: E402


class ScriptedWhisper:
    """Stands in for faster-whisper in the voice check: the AUDIO path (capture, resampling, VAD, upload) is real,
    the words are scripted. Real recognition quality is a manual Windows test (MAN-21/22)."""

    def __init__(self, size: str, device: str = "cpu", compute_type: str = "int8", **_: object) -> None:
        pass

    def transcribe(self, audio, language=None, beam_size=1, vad_filter=False):  # noqa: ANN001
        from types import SimpleNamespace

        size = len(audio.read())
        return iter([SimpleNamespace(text="what time is it")]), SimpleNamespace(language="en",
                                                                                 language_probability=0.9 + size * 0)


def speech_wav(path: Path) -> bool:
    """A looping test signal for Chrome's fake microphone: silence, 'Hey Jarvis', a short pause, a command,
    silence - spoken by eSpeak NG (synthetic voice, not a human)."""
    import io
    import wave

    from app.voice import espeak

    if espeak.available() is not None:  # None = available, otherwise the reason
        return False
    eng = espeak.engine()

    def pcm(text: str) -> bytes:
        with wave.open(io.BytesIO(eng.synth(text, "en", 150))) as w:
            return w.readframes(w.getnframes())

    rate = eng.sample_rate
    silence = lambda s: b"\x00\x00" * int(rate * s)  # noqa: E731
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate)  # noqa: E702
        w.writeframes(silence(1.5) + pcm("Hey Jarvis") + silence(0.5) + pcm("what time is it") + silence(4.0))
    return True


def voice_check(pw, exe, tmp: Path, check, shots) -> None:  # noqa: ANN001
    """0.6: hands-free voice end to end in Chrome with a fake microphone that plays an eSpeak recording:
    AudioWorklet capture -> 16 kHz PCM -> WebSocket -> local 'Hey JARVIS' model -> VAD end of speech ->
    /api/voice/transcribe (scripted words) -> chat -> sentence-wise speech output (eSpeak WAV via <audio>);
    then the global mute closes the microphone."""
    import json
    import urllib.request

    import uvicorn

    cache = Path.home() / ".cache" / "jarvis-test-models" / "wakeword"
    wav = tmp / "speech.wav"
    if not speech_wav(wav):
        check("voice: eSpeak NG available for the test signal", False, "install the 'tts' extra")
        return
    port3 = free_port()
    home3 = tmp / "voice"
    settings3 = Settings(_env_file=None, db_path=home3 / "data" / "jarvis.db", port=port3, desktop_backend="mock",
                         desktop_overlay=False, search_provider="none", watch_interval_s=0)
    have_models = all((cache / f).is_file() for f in ("melspectrogram.onnx", "embedding_model.onnx",
                                                    "hey_jarvis_v0.1.onnx"))
    if have_models:
        target = settings3.data_path("models") / "wakeword"
        target.mkdir(parents=True, exist_ok=True)
        for f in cache.iterdir():
            shutil.copy(f, target / f.name)
        from app.voice.wakeword import write_manifest

        write_manifest(target)
    server3 = uvicorn.Server(uvicorn.Config(create_app(settings3, provider=Script(), whisper_factory=ScriptedWhisper),
                                            host="127.0.0.1", port=port3, log_level="warning"))
    threading.Thread(target=server3.run, daemon=True).start()
    for _ in range(100):
        try:
            socket.create_connection(("127.0.0.1", port3), 0.2).close()
            break
        except OSError:
            time.sleep(0.05)
    base3 = f"http://127.0.0.1:{port3}"
    args3 = ["--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream",
             f"--use-file-for-fake-audio-capture={wav}", "--autoplay-policy=no-user-gesture-required"]
    browser3 = (pw.chromium.launch(executable_path=exe, headless=True, args=args3) if exe
                else pw.chromium.launch(headless=True, args=args3))
    page = browser3.new_page(viewport={"width": 1366, "height": 860})
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.goto(base3 + "/")
    page.select_option("#ui-lang", "en")

    def call(method: str, path: str, body: dict | None = None):  # noqa: ANN202
        return page.evaluate("""async ([m, p, b]) => {
            const r = await fetch(p, {method: m, credentials: "same-origin", headers: {"Content-Type": "application/json",
              "X-CSRF-Token": document.querySelector('meta[name="csrf-token"]').content}, body: b ? JSON.stringify(b) : undefined});
            return {status: r.status, body: await r.json().catch(() => null)};
        }""", [method, path, body])

    call("PUT", "/api/modes/current", {"mode": "hybrid"})
    res = call("PATCH", "/api/voice/settings", {"stt_engine": "local_whisper", "tts_engine": "espeak", "tts_mode": "always",
                                                 "wake_mode": "wake" if have_models else "conversation"})
    check("voice: settings saved (local recognition, eSpeak output)", res["status"] == 200, json.dumps(res)[:200])
    page.reload()
    page.select_option("#ui-lang", "en")
    started = time.monotonic()
    page.click("#handsfree")
    try:
        page.wait_for_selector("#handsfree[aria-pressed=true]", timeout=15000)
    except Exception:  # noqa: BLE001
        pass
    check("voice: microphone indicator visible while hands-free is on",
          page.locator("#rec-indicator").is_visible() and page.get_attribute("#handsfree", "aria-pressed") == "true",
          f"{page.locator('#exec-status').inner_text()!r} {'; '.join(errors[:3])}")
    try:
        page.locator(".msg-user").first.wait_for(timeout=45000)
    except Exception:  # noqa: BLE001
        check("voice: a spoken command reached the chat", False,
              f"{page.locator('#rec-text').inner_text()!r} {page.locator('#exec-status').inner_text()!r} "
              f"{'; '.join(errors[:3])}")
        browser3.close()
        server3.should_exit = True
        return
    heard = page.locator(".msg-user").first.inner_text()
    check("voice: wake word -> end of speech -> recognised command sent" if have_models else
          "voice: end of speech -> recognised command sent (wake models not cached: conversation mode)",
          "what time is it" in heard.lower(), f"{heard!r} after {time.monotonic() - started:.1f} s")
    page.locator(".msg-assistant").first.wait_for(timeout=30000)
    deadline = time.monotonic() + 20
    metrics: dict = {}
    while time.monotonic() < deadline:
        metrics = call("GET", "/api/voice/metrics")["body"]["metrics"]
        if any(k.startswith("first_audio_ms") for k in metrics):
            break
        time.sleep(0.5)
    check("voice: reply spoken (first audio measured)", any(k.startswith("first_audio_ms") for k in metrics),
          json.dumps(metrics)[:300])
    check("voice: end of speech measured", any(k.startswith("end_of_speech_ms") for k in metrics))
    if shots:
        page.screenshot(path=str(shots / "v6_handsfree.png"))
    page.click("#mute")
    time.sleep(0.5)
    state = call("GET", "/api/voice/config")["body"]
    check("voice: global mute stops hands-free, hides the indicator and is stored",
          state["muted"] and page.get_attribute("#handsfree", "aria-pressed") == "false"
          and page.locator("#handsfree").is_disabled() and not page.locator("#rec-indicator").is_visible())
    sent = urllib.request.Request(base3 + "/health")
    check("voice: no page errors", not errors and urllib.request.urlopen(sent, timeout=5).status == 200,
          "; ".join(errors[:3]))
    browser3.close()
    server3.should_exit = True


class FakeCapture:
    """0.6 screen check: two monitors and a screen image with a visible error line (no real desktop here)."""

    def __init__(self) -> None:
        self.changed = False

    def monitors(self):  # noqa: ANN201
        return [{"name": "DISPLAY1", "primary": True, "left": 0, "top": 0, "width": 1600, "height": 900},
                {"name": "DISPLAY2", "primary": False, "left": 1600, "top": 0, "width": 1280, "height": 1024}]

    def __call__(self, bbox):  # noqa: ANN001, ANN204
        from PIL import Image, ImageDraw, ImageFont

        x0, y0, w, h = bbox if bbox else (0, 0, 2880, 1024)
        img = Image.new("RGB", (w, h), "white")
        draw = ImageDraw.Draw(img)
        candidates = ["/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "C:/Windows/Fonts/arial.ttf",
                      "/System/Library/Fonts/Supplemental/Arial.ttf"]
        path = next((c for c in candidates if Path(c).is_file()), None)
        font = ImageFont.truetype(path, 30) if path else ImageFont.load_default()
        # at x=1700 (second monitor): outside the simulated VS Code window, which is excluded in this check
        draw.text((1700 - x0, 300 - y0), "Export failed: could not save report.xlsx", fill="black", font=font)
        if self.changed:
            draw.rectangle([400 - x0, 400 - y0, 900 - x0, 700 - y0], fill=(20, 90, 200))
        return img


class Script:
    """A scripted model: answers by keyword of the user's message (stateless, like a real provider)."""

    name, kind, model, external = "scripted", "real", "ui-check", False

    async def complete(self, request: ProviderRequest) -> ProviderResponse:
        user = next((m.content for m in reversed(request.messages) if m.role == "user"), "")
        done = len(request.rounds)
        if "plan.md" in user:
            if done == 0:
                return ProviderResponse(tool_calls=(ToolCall("p1", "update_plan", {"steps": [
                    {"title": "Write the plan file", "status": "in_progress"}, {"title": "Report"}]}),))
            if done == 1:
                return ProviderResponse(tool_calls=(ToolCall("g1", "generate_document", {
                    "path": "jarvis-output/plan.md", "format": "md", "title": "Plan", "content": "# Plan\n- read"}),))
            if done == 2:  # a careful model closes its plan before answering
                return ProviderResponse(tool_calls=(ToolCall("p2", "update_plan", {"steps": [
                    {"title": "Write the plan file", "status": "done"}, {"title": "Report", "status": "done"}]}),))
            return ProviderResponse(text="The plan is saved as jarvis-output/plan.md.")
        if "clocks" in user:
            zones = ["UTC", "Asia/Tokyo", "Asia/Riyadh"]
            if done < len(zones):
                return ProviderResponse(tool_calls=(ToolCall(f"t{done}", "get_time", {"timezone": zones[done]}),))
            return ProviderResponse(text="All three clocks read.")
        return ProviderResponse(text="OK.")


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--screenshots", default=None)
    args = parser.parse_args()
    import uvicorn
    from playwright.sync_api import sync_playwright

    tmp = Path(tempfile.mkdtemp(prefix="jarvis-ui-"))
    port = free_port()
    settings = Settings(_env_file=None, db_path=tmp / "data" / "jarvis.db", port=port, desktop_backend="mock",
                        desktop_overlay=False, max_tool_rounds=2, search_provider="none", watch_interval_s=0)
    fake_capture = FakeCapture()
    app = create_app(settings, provider=Script(), capture_backend=fake_capture)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(100):
        try:
            socket.create_connection(("127.0.0.1", port), 0.2).close()
            break
        except OSError:
            time.sleep(0.05)
    (tmp / "uni").mkdir()
    shots = Path(args.screenshots) if args.screenshots else None
    results: list[tuple[str, bool, str]] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        results.append((name, ok, detail))
        print(f"[{'PASS' if ok else 'FAIL'}] {name} {detail}")

    exe = shutil.which("google-chrome") or shutil.which("chromium")
    errors: list[str] = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=exe, headless=True) if exe else pw.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1366, "height": 860})
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: errors.append(str(e)))
        base = f"http://127.0.0.1:{port}"
        page.goto(base + "/")
        page.select_option("#ui-lang", "en")

        def send(text: str) -> None:
            page.fill("#message", text)
            page.click("#send")

        # 1. approval -> confirm -> the run continues by itself
        send("save my study plan as plan.md")
        page.wait_for_selector(".approval button.btn-danger", timeout=15000)
        check("approval card shown", True)
        if shots:
            page.screenshot(path=str(shots / "v4_approval.png"))
        page.click(".approval button.btn-danger")
        page.locator("#transcript").get_by_text("The plan is saved").first.wait_for(timeout=15000)
        check("task continued after approval", True, "continuation reply in the conversation")
        files_line = page.locator("#transcript").inner_text()
        check("artifact listed in reply", "Files: jarvis-output/plan.md" in files_line)
        if shots:
            page.screenshot(path=str(shots / "v4_continuation.png"))

        # 2. timeline: plan + report with a download link
        page.click("#tab-timeline")
        page.wait_for_selector(".report-card", timeout=10000)
        href = page.locator(".report-card a").first.get_attribute("href") or ""
        check("report card with download link", href.startswith("/api/files/download?path="), href)
        check("model plan rendered", page.locator(".model-plan li").count() == 2)
        dl = page.request.get(base + href)
        check("artifact downloads as attachment", dl.status == 200 and "attachment" in dl.headers.get(
            "content-disposition", ""))
        if shots:
            page.screenshot(path=str(shots / "v4_report.png"))

        # 3. pause at the request's step limit -> Continue
        page.click("#tab-activity")
        send("read the clocks of three cities")
        page.locator("#transcript").get_by_text("Paused").first.wait_for(timeout=15000)
        page.click("#tab-timeline")
        page.wait_for_selector("#timeline button:has-text('Continue')", timeout=10000)
        check("paused run offers Continue", True)
        if shots:
            page.screenshot(path=str(shots / "v4_paused.png"))
        page.click("#timeline button:has-text('Continue')")
        try:
            page.locator("#transcript").get_by_text("All three clocks read").first.wait_for(timeout=15000)
        except Exception:
            print("TRANSCRIPT:", page.locator("#transcript li").count(), page.locator("#transcript").inner_text()); page.screenshot(path="/tmp/shots/fail.png")
            print("TIMELINE:", page.locator("#timeline").inner_text()[:300]); print("ERRORS:", errors)
            raise
        check("Continue resumes the run", True)

        # 4. per-tool rules
        page.click("#open-permissions")
        page.wait_for_selector("details.tool-perms", timeout=10000)
        page.click("details.tool-perms summary")
        page.select_option("select[aria-label='get_time']", "ask")
        saved = False
        for _ in range(40):  # the change is saved asynchronously
            rules = page.request.get(base + "/api/permissions").json()["tools"]
            if any(t["tool"] == "get_time" and t["override"] == "ask" for t in rules):
                saved = True
                break
            time.sleep(0.1)
        check("per-tool rule saved", saved)
        if shots:
            page.screenshot(path=str(shots / "v4_tool_rules.png"))
        page.keyboard.press("Escape")

        # 4b. (0.6) screen panel: monitor choice, local summary with the visible error, excluded app blacked out,
        # owner-started watch with the visible banner, stop from the banner
        saved = page.evaluate("""async () => (await fetch('/api/screen/privacy', {method: 'PUT', credentials: 'same-origin',
            headers: {'Content-Type': 'application/json', 'X-CSRF-Token': document.querySelector('meta[name=csrf-token]').content},
            body: JSON.stringify({excluded_apps: ['code.exe']})})).status""")
        check("screen: exclusion list saved", saved == 200, str(saved))
        page.click("#open-control")
        page.wait_for_selector("#control-body select[aria-label='What to capture']", timeout=10000)
        options = page.locator("#control-body select[aria-label='What to capture'] option").all_inner_texts()
        check("screen: both monitors offered", sum("Monitor" in o for o in options) == 2, "; ".join(options))
        page.select_option("#control-body select[aria-label='What to capture']", "screen")
        page.click("#control-body button:has-text('Take screenshot now')")
        page.wait_for_selector("#control-body .screen-preview img", timeout=20000)
        preview = page.locator("#control-body .screen-preview").inner_text()
        check("screen: local summary shows the error, excluded app blacked out",
              "Export failed" in preview and "blacked out" in preview, preview[:300] + " " + "; ".join(errors[-3:]))
        page.select_option("#control-body select[aria-label='Notify when']", "change")
        page.click("#control-body button:has-text('Start watching')")
        page.wait_for_selector("#watch-stop:not([hidden])", timeout=10000)
        banner = page.locator("#control-banner").inner_text()
        check("screen: watch banner visible", "watching the screen" in banner, banner[:200])
        if shots:
            page.screenshot(path=str(shots / "v6_screen.png"))
        # the page behind the modal dialog is inert: the dialog's own STOP strip must work
        strip = page.locator("#dlg-control .dialog-stop")
        check("screen: dialog shows STOP and stop-watching while the page is inert",
              strip.locator(".btn-stop").is_visible() and strip.locator(".dialog-watch-stop").is_visible())
        strip.locator(".dialog-watch-stop").click()
        page.wait_for_selector("#control-banner", state="hidden", timeout=10000)
        check("screen: watch stopped from inside the dialog",
              page.request.get(base + "/api/screen/watch").json()["watching"] is False)
        page.keyboard.press("Escape")

        # 5. Arabic RTL timeline
        page.select_option("#ui-lang", "ar")
        page.click("#tab-timeline")
        time.sleep(0.5)
        check("Arabic layout is RTL", page.evaluate("document.documentElement.dir") == "rtl")
        if shots:
            page.screenshot(path=str(shots / "v4_arabic_timeline.png"))

        # 5b. (0.7.0) Integrations, Extensions, Workflows dialogs in Arabic (RTL) and English
        for lang in ("ar", "en"):
            page.select_option("#ui-lang", lang)
            page.click("#open-integrations")
            page.wait_for_selector("#integrations-body .card", timeout=10000)
            cards = page.locator("#integrations-body .card").count()
            check(f"0.7 integrations dialog lists connectors ({lang})", cards >= 13, f"{cards} cards")
            gmail = page.locator("#integrations-body .card", has_text="Gmail").first
            check(f"0.7 connectors are labelled as simulation-tested ({lang})",
                  gmail.locator(".chip.warn").count() >= 1)
            page.keyboard.press("Escape")
            page.click("#open-extensions")
            page.wait_for_selector("#extensions-body .banner-inline", timeout=10000)
            check(f"0.7 extensions dialog shows the third-party warning ({lang})",
                  page.locator("#extensions-body .banner-inline").count() == 1)
            page.keyboard.press("Escape")
            page.click("#open-workflows")
            page.wait_for_selector("#workflows-body textarea", timeout=10000, state="attached")
            check(f"0.7 workflows dialog has the editor ({lang})", page.locator("#workflows-body textarea").count() == 1)
            if shots:
                page.screenshot(path=str(shots / f"v7_workflows_{lang}.png"))
            page.keyboard.press("Escape")
        page.click("#open-workflows")
        page.wait_for_selector("#workflows-body textarea", timeout=10000, state="attached")
        page.locator("#workflows-body details summary").first.click()
        page.fill("#workflows-body textarea", '{"name": "UI check", "tasks": [{"id": "ask", "kind": "approval", '
                  '"message": "Go on?"}, {"id": "t", "kind": "tool", "tool": "get_time", "after": ["ask"]}]}')
        page.locator("#workflows-body details button.btn-primary").first.click()
        page.wait_for_selector("#workflows-body .card:has-text('UI check')", timeout=10000)
        page.locator("#workflows-body .card:has-text('UI check') button.btn-primary").first.click()

        def reopen_until(selector: str) -> bool:
            for _ in range(20):  # the engine works in the background; re-render until the state shows
                page.keyboard.press("Escape")
                time.sleep(0.5)
                page.click("#open-workflows")
                try:
                    page.wait_for_selector(selector, timeout=1000)
                    return True
                except Exception:
                    app.state.services.hub.workflows.tick()
            return False

        check("0.7 workflow run waits for approval", reopen_until("#workflows-body .card:has-text('waiting')"))
        page.locator("#workflows-body details:has-text('Steps')").first.locator("summary").click()
        page.wait_for_selector("#workflows-body .task-row button.btn-danger", timeout=10000)
        check("0.7 workflow approval shown in the dashboard", True)
        with page.expect_response(lambda r: "/decision" in r.url, timeout=10000) as decided:
            page.locator("#workflows-body .task-row button.btn-danger").first.click()
        check("0.7 workflow decision accepted", decided.value.status == 200,
              f"{decided.value.status} {decided.value.text()[:200]}")
        # step 4 set get_time to "ask": the owner's per-tool rule applies inside workflows too
        waiting_again = False
        for _ in range(20):
            app.state.services.hub.workflows.tick()
            run_state = app.state.services.hub.workflows.runs(limit=1)[0]
            if run_state["status"] == "waiting_approval":
                waiting_again = True
                break
            time.sleep(0.3)
        check("0.7 per-tool 'ask' rule applies inside workflows", waiting_again)
        reopen_until("#workflows-body .card:has-text('waiting')")
        page.locator("#workflows-body details:has-text('Steps')").first.locator("summary").click()
        page.wait_for_selector("#workflows-body .task-row button.btn-danger", timeout=10000)
        with page.expect_response(lambda r: "/decision" in r.url, timeout=10000):
            page.locator("#workflows-body .task-row button.btn-danger").first.click()
        finished = reopen_until("#workflows-body .card:has-text('done')")
        runs_now = app.state.services.hub.workflows.runs(limit=1)
        check("0.7 approved workflow finished", finished, str([(r["status"], r["error"]) for r in runs_now]))
        if shots:
            page.screenshot(path=str(shots / "v7_workflow_done.png"))
        page.keyboard.press("Escape")
        page.select_option("#ui-lang", "ar")

        # 6. mobile width
        page.set_viewport_size({"width": 390, "height": 844})
        time.sleep(0.3)
        overflow = page.evaluate("document.documentElement.scrollWidth > window.innerWidth + 2")
        check("no horizontal overflow on a phone", not overflow)
        if shots:
            page.screenshot(path=str(shots / "v4_mobile_ar.png"))

        # 6b. (0.6) quick window: mode list, microphone mute, one command, emergency STOP (then re-armed)
        quick = browser.new_page(viewport={"width": 400, "height": 640})
        quick.on("pageerror", lambda e: errors.append(str(e)))
        quick.goto(base + "/quick")
        for _ in range(100):  # (no wait_for_function: the strict CSP forbids eval)
            if quick.locator("#mode-select option").count() >= 5:
                break
            time.sleep(0.1)
        check("quick: operating modes listed", quick.locator("#mode-select option").count() >= 5)
        quick.click("#q-mute")
        quick.wait_for_selector("#q-mute[aria-pressed=true]", timeout=5000)
        muted = quick.request.get(base + "/api/voice/config").json()["muted"]
        quick.click("#q-mute")
        quick.wait_for_selector("#q-mute[aria-pressed=false]", timeout=5000)
        check("quick: microphone mute toggles the global mute", muted is True)
        quick.fill("#q-text", "hello JARVIS")
        sent_at = time.monotonic()
        quick.click("#q-send")
        time.sleep(0.2)
        for _ in range(400):  # the send button is disabled until the request has finished
            if not quick.locator("#q-send").is_disabled():
                break
            time.sleep(0.05)
        answered = quick.locator("#q-reply").inner_text()
        check("quick: command answered (scripted model says OK.)", answered.strip() == "OK.",
              f"{answered[:80]!r} after {time.monotonic() - sent_at:.1f} s")
        quick.click("#q-stop")
        quick.wait_for_selector("#q-stopped:not([hidden])", timeout=10000)
        check("quick: STOP latches the emergency stop", quick.request.get(base + "/api/stop").json()["latched"])
        if shots:
            quick.screenshot(path=str(shots / "v6_quick.png"))
        overflow_q = quick.evaluate("document.documentElement.scrollWidth > window.innerWidth + 2")
        check("quick: fits a small window", not overflow_q)
        quick.evaluate("""async () => fetch('/api/stop/rearm', {method: 'POST', credentials: 'same-origin',
            headers: {'X-CSRF-Token': document.querySelector('meta[name=csrf-token]').content}})""")
        quick.close()
        browser.close()

        # 7. (0.5) first-run wizard on a second instance without a scripted model: offline choice, microphone
        # (Chrome's fake audio device), folder, desktop check (mock), finish -> main UI without the setup hint
        port2 = free_port()
        home2 = tmp / "wizard"
        settings2 = Settings(_env_file=None, db_path=home2 / "data" / "jarvis.db", port=port2,
                             desktop_backend="mock", desktop_overlay=False, search_provider="none",
                             watch_interval_s=0, env_path=home2 / ".env")
        server2 = uvicorn.Server(uvicorn.Config(create_app(settings2), host="127.0.0.1", port=port2,
                                                log_level="warning"))
        threading.Thread(target=server2.run, daemon=True).start()
        for _ in range(100):
            try:
                socket.create_connection(("127.0.0.1", port2), 0.2).close()
                break
            except OSError:
                time.sleep(0.05)
        (home2 / "Docs").mkdir(parents=True)
        args2 = ["--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream"]
        browser2 = (pw.chromium.launch(executable_path=exe, headless=True, args=args2) if exe
                    else pw.chromium.launch(headless=True, args=args2))
        ctx2 = browser2.new_context(viewport={"width": 1100, "height": 900})
        ctx2.grant_permissions(["microphone"], origin=f"http://127.0.0.1:{port2}")
        wiz = ctx2.new_page()
        wiz.on("console", lambda m: errors.append("setup: " + m.text) if m.type == "error" else None)
        wiz.on("pageerror", lambda e: errors.append("setup: " + str(e)))
        base2 = f"http://127.0.0.1:{port2}"
        wiz.goto(base2 + "/")
        try:
            wiz.locator("#setup-hint").wait_for(state="visible", timeout=10000)
            hint = True
        except Exception:  # noqa: BLE001
            hint = False
        check("main UI shows the setup hint before setup", hint)
        wiz.goto(base2 + "/setup")
        wiz.select_option("#setup-lang", "en")
        wiz.check("input[name=prov][value=fake]")
        wiz.click("#save-provider")
        wiz.locator("#provider-result").get_by_text("Saved").wait_for(timeout=10000)
        check("wizard: offline choice saved", "JARVIS_PROVIDER=fake" in (home2 / ".env").read_text("utf-8"))
        wiz.click("#mic-test")
        wiz.locator("#mic-result").get_by_text("Microphone").wait_for(timeout=15000)
        check("wizard: microphone test (fake audio device)", wiz.locator("#mic-result").inner_text() ==
              "Microphone works", wiz.locator("#mic-result").inner_text())
        wiz.fill("#folder-path", str(home2 / "Docs"))
        wiz.click("#add-folder")
        wiz.locator("#folder-list li").first.wait_for(timeout=10000)
        check("wizard: folder authorized", "docs" in wiz.locator("#folder-list").inner_text().lower())
        wiz.click("#desktop-try")
        wiz.locator("#desktop-result").get_by_text("Notepad").wait_for(timeout=15000)
        check("wizard: desktop check (mock backend)", "Notepad: OK" in wiz.locator("#desktop-result").inner_text(),
              wiz.locator("#desktop-result").inner_text())
        if shots:
            wiz.screenshot(path=str(shots / "v5_setup.png"), full_page=True)
        # 0.6: mode step - recommendation from the detected hardware, choice saved at once
        wiz.locator("#mode-choice option").first.wait_for(state="attached", timeout=10000)
        options = wiz.locator("#mode-choice option").all_inner_texts()
        check("wizard: operating modes offered with a recommendation",
              len(options) >= 6 and any("recommended" in o for o in options), "; ".join(options))
        wiz.select_option("#mode-choice", "eco")
        wiz.locator("#mode-result").get_by_text("Mode saved").wait_for(timeout=10000)
        saved_mode = wiz.request.get(base2 + "/api/modes").json()["current"]
        check("wizard: mode saved", saved_mode == "eco", saved_mode)
        wiz.select_option("#setup-lang", "ar")
        check("wizard: Arabic is RTL", wiz.evaluate("document.documentElement.dir") == "rtl")
        if shots:
            wiz.screenshot(path=str(shots / "v5_setup_ar.png"), full_page=True)
        wiz.click("#finish")
        wiz.wait_for_url(base2 + "/", timeout=10000)
        time.sleep(0.8)
        check("wizard: finished, hint gone", not wiz.locator("#setup-hint").is_visible())
        browser2.close()
        server2.should_exit = True
        voice_check(pw, exe, tmp, check, shots)
    check("no console errors", not errors, "; ".join(errors[:3]))
    server.should_exit = True
    failed = [r for r in results if not r[1]]
    print(f"\n{len(results) - len(failed)}/{len(results)} UI checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
