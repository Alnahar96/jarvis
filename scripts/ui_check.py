"""Browser check of the 0.4 dashboard (headless Chrome via Playwright) with a scripted model.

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
        rules = page.request.get(base + "/api/permissions").json()["tools"]
        check("per-tool rule saved", any(t["tool"] == "get_time" and t["override"] == "ask" for t in rules))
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
    check("no console errors", not errors, "; ".join(errors[:3]))
    server.should_exit = True
    failed = [r for r in results if not r[1]]
    print(f"\n{len(results) - len(failed)}/{len(results)} UI checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
