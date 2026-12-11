"""Browser check of the 0.4 dashboard and the 0.5 setup wizard (headless Chrome via Playwright) with a scripted model.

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
    app = create_app(settings, provider=Script())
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

        # 5. Arabic RTL timeline
        page.select_option("#ui-lang", "ar")
        page.click("#tab-timeline")
        time.sleep(0.5)
        check("Arabic layout is RTL", page.evaluate("document.documentElement.dir") == "rtl")
        if shots:
            page.screenshot(path=str(shots / "v4_arabic_timeline.png"))

        # 6. mobile width
        page.set_viewport_size({"width": 390, "height": 844})
        time.sleep(0.3)
        overflow = page.evaluate("document.documentElement.scrollWidth > window.innerWidth + 2")
        check("no horizontal overflow on a phone", not overflow)
        if shots:
            page.screenshot(path=str(shots / "v4_mobile_ar.png"))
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
    check("no console errors", not errors, "; ".join(errors[:3]))
    server.should_exit = True
    failed = [r for r in results if not r[1]]
    print(f"\n{len(results) - len(failed)}/{len(results)} UI checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
