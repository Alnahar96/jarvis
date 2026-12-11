"""Controlled browser (Playwright) with its own profile under data/browser-profile.

- Never the owner's everyday browser profile: no saved passwords, cookies or extensions are reachable.
- All Playwright calls run on one dedicated thread (Playwright's sync API is single-threaded).
- Every request is checked: only http/https; loopback/private network addresses are blocked unless allowed;
  file://, chrome:// and similar schemes are refused; downloads are refused (use download_file instead).
- Reading is BROWSER_READ. Typing/clicking is BROWSER_WRITE (asks). Submitting a form is a separate tool that
  ALWAYS asks. Password, payment-card and one-time-code fields are never filled.
- CAPTCHAs are reported, never solved. Consumer AI web apps (chatgpt.com, gemini.google.com, ...) are refused:
  JARVIS uses official APIs only.
"""

from __future__ import annotations

import queue
import re
import sys
import threading
import urllib.parse
from collections.abc import Callable
from concurrent.futures import Future
from typing import Any

from ..tool_errors import ToolError
from ..untrusted import injection_signals, wrap
from ..util import iso
from .fetch import domain_policy, check_url, is_public_ip, resolve_host

BLOCKED_HOSTS = ("chatgpt.com", "chat.openai.com", "gemini.google.com", "bard.google.com", "claude.ai",
                 "copilot.microsoft.com", "aistudio.google.com/prompts")
SENSITIVE_FIELD = re.compile(r"(passw|kennw|card|cc-|cvc|cvv|iban|otp|one-time|2fa|tan\b|pin\b|ssn|security.?code)", re.I)
PAGE_TEXT_JS = "() => (document.body ? document.body.innerText : '')"
FORMS_JS = """() => Array.from(document.querySelectorAll('input,textarea,select,button')).slice(0, 120).map((e, i) => ({
  index: i, tag: e.tagName.toLowerCase(), type: (e.getAttribute('type') || '').toLowerCase(),
  name: e.getAttribute('name') || '', id: e.id || '', placeholder: e.getAttribute('placeholder') || '',
  label: (e.labels && e.labels[0] ? e.labels[0].innerText : (e.getAttribute('aria-label') || '')).trim().slice(0, 80),
  autocomplete: e.getAttribute('autocomplete') || '', text: (e.innerText || e.value || '').trim().slice(0, 60),
  form: e.form ? Array.from(document.forms).indexOf(e.form) : -1 }))"""


def blocked_host(url: str) -> bool:
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    return any(host == b.split("/")[0] or host.endswith("." + b.split("/")[0]) for b in BLOCKED_HOSTS)


class BrowserController:
    def __init__(self, settings: Any, hub: Any, factory: Callable[[Any], Any] | None = None) -> None:
        self.settings = settings
        self.hub = hub
        self.factory = factory  # tests may inject a launcher returning a Playwright BrowserContext
        self._tasks: queue.Queue[tuple[Callable[[], Any], Future[Any]] | None] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._pw: Any = None
        self._context: Any = None
        self._page: Any = None
        self.blocked_requests = 0
        self.last_error: str | None = None

    # ------------------------------------------------------------------ status and lifecycle
    def status(self) -> dict[str, Any]:
        import importlib.util

        installed = importlib.util.find_spec("playwright") is not None  # checked without loading it (0.5)
        if not self.settings.feature_browser:
            return {"available": False, "installed": installed, "reason": "feature switched off "
                    "(JARVIS_FEATURE_BROWSER=false)"}
        url = None
        if self._page is not None:
            try:
                url = self._page.url
            except Exception:  # noqa: BLE001
                url = None
        return {"available": installed, "running": self._context is not None, "url": url,
                "channel": self._channel(), "headless": self.settings.browser_headless,
                "profile": "data/browser-profile (separate from your own browser)",
                "blocked_requests": self.blocked_requests, "last_error": self.last_error,
                "reason": None if installed else "pip install playwright (Windows: uses Microsoft Edge, no download)"}

    def _channel(self) -> str | None:
        if self.settings.browser_channel:
            return self.settings.browser_channel
        return "msedge" if sys.platform == "win32" and not self.settings.browser_executable else None

    def _run(self, fn: Callable[[], Any], timeout: float = 45.0) -> Any:
        if self.hub.stop.latched:
            raise ToolError("emergency_stop_active")
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._loop, name="jarvis-browser", daemon=True)
            self._thread.start()
        future: Future[Any] = Future()
        self._tasks.put((fn, future))
        try:
            return future.result(timeout=timeout)
        except TimeoutError:
            raise ToolError("browser_timeout") from None

    def _effect(self, action: str, target: str, task: Callable[[], Any]) -> Any:
        """A page interaction with possible effects (0.5): refused after cancellation, logged before/after."""
        from ..execution import perform

        return perform("browser_action", {"action": action, "target": str(target)[:120]}, lambda: self._run(task))

    def _loop(self) -> None:
        while True:
            item = self._tasks.get()
            if item is None:
                break
            fn, future = item
            try:
                future.set_result(fn())
            except BaseException as exc:  # noqa: BLE001 - delivered to the caller
                future.set_exception(exc)
        self._shutdown()

    def _ensure(self) -> Any:
        if self._context is not None:
            return self._context
        if self.factory is not None:
            self._context = self.factory(self)
        else:
            try:
                from playwright.sync_api import sync_playwright
            except ImportError:
                raise ToolError("browser_unavailable") from None
            self._pw = sync_playwright().start()
            kwargs: dict[str, Any] = {"headless": self.settings.browser_headless, "accept_downloads": False,
                                      "java_script_enabled": True, "locale": "en-US",
                                      # No background traffic from JARVIS's browser (updates, sync, telemetry).
                                      "args": ["--disable-background-networking", "--disable-component-update",
                                               "--disable-sync", "--no-first-run", "--disable-default-apps",
                                               "--metrics-recording-only", "--disable-domain-reliability"]}
            if self.settings.browser_executable:
                kwargs["executable_path"] = self.settings.browser_executable
            elif self._channel():
                kwargs["channel"] = self._channel()
            try:
                self._context = self._pw.chromium.launch_persistent_context(
                    str(self.settings.data_path("browser-profile")), **kwargs)
            except Exception as exc:  # noqa: BLE001
                self.last_error = type(exc).__name__
                self._shutdown()
                raise ToolError("browser_launch_failed") from None
        self._context.route("**/*", self._guard_route)
        self._context.set_default_timeout(20_000)
        pages = self._context.pages
        self._page = pages[0] if pages else self._context.new_page()
        return self._context

    def _guard_route(self, route: Any) -> None:
        url = route.request.url
        if url.startswith(("data:", "blob:", "about:")):
            route.continue_()
            return
        try:
            parts = check_url(url)
            if blocked_host(url):
                raise ToolError("consumer_ai_site_blocked")
            domain_policy(url, self.settings)
            host = parts.hostname or ""
            allow_private = self.settings.web_allow_private_hosts
            if re.fullmatch(r"[\d.]+|[0-9a-f:]+", host) and not allow_private and not is_public_ip(host):
                raise ToolError("private_address_blocked")
            if not re.fullmatch(r"[\d.]+|[0-9a-f:]+", host):
                resolve_host(host, parts.port or 443, allow_private)
        except ToolError:
            self.blocked_requests += 1
            route.abort("blockedbyclient")
            return
        route.continue_()

    def _shutdown(self) -> None:
        for closer in (lambda: self._context and self._context.close(), lambda: self._pw and self._pw.stop()):
            try:
                closer()
            except Exception:  # noqa: BLE001
                pass
        self._context = self._page = self._pw = None

    def emergency_close(self) -> None:
        if self._context is None:
            return
        done = threading.Event()

        def close() -> None:
            self._shutdown()
            done.set()

        future: Future[Any] = Future()
        self._tasks.put((close, future))
        done.wait(5)

    def close(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            self._tasks.put(None)
            self._thread.join(5)

    # ------------------------------------------------------------------ actions (run on the browser thread)
    def open(self, url: str, *, max_chars: int = 5000) -> dict[str, Any]:
        check_url(url)
        from ..privacy import require

        require(getattr(self.hub, "privacy", None), "web", url)  # 0.6: private mode
        if blocked_host(url):
            raise ToolError("consumer_ai_site_blocked")
        domain_policy(url, self.settings)

        def task() -> dict[str, Any]:
            self._ensure()
            self._settle()
            response = None
            try:
                response = self._page.goto(url, wait_until="domcontentloaded")
            except Exception as exc:  # noqa: BLE001
                message = str(exc)
                self.last_error = message.splitlines()[0][:200]
                if f'interrupted by another navigation to "{url}"' in message:
                    self._page.wait_for_load_state("domcontentloaded")  # it is loading the very page we asked for
                else:
                    self._settle(force=True)
                    code = "blocked_by_jarvis" if "ERR_BLOCKED_BY_CLIENT" in message else type(exc).__name__
                    raise ToolError(f"navigation_failed:{code}") from None
            return self._snapshot(response.status if response else None, max_chars)

        return self._run(task)

    def _settle(self, force: bool = False) -> None:
        """After a refused navigation Chrome commits an error page asynchronously; wait until the tab is quiet
        on about:blank so that it cannot interrupt the next navigation."""
        page = self._page
        if page is None or not (force or page.url.startswith("chrome-error://")):
            return
        for _ in range(5):
            try:
                page.wait_for_timeout(150)
                page.goto("about:blank", wait_until="load")
                if page.url == "about:blank":
                    return
            except Exception:  # noqa: BLE001 - interrupted by the error page: try again
                continue

    def read(self, *, max_chars: int = 5000) -> dict[str, Any]:
        def task() -> dict[str, Any]:
            if self._page is None:
                raise ToolError("no_page_open")
            return self._snapshot(None, max_chars)

        return self._run(task)

    def _snapshot(self, status: int | None, max_chars: int) -> dict[str, Any]:
        page = self._page
        text = page.evaluate(PAGE_TEXT_JS) or ""
        fields = page.evaluate(FORMS_JS)
        links = page.evaluate("() => Array.from(document.links).slice(0, 40).map(a => ({url: a.href, text: "
                              "(a.innerText || '').trim().slice(0, 80)}))")
        captcha = bool(re.search(r"captcha|i'?m not a robot|verify you are human", text, re.I)) or bool(
            page.query_selector("iframe[src*='recaptcha'], iframe[src*='hcaptcha'], iframe[src*='turnstile']"))
        for field in fields:
            field["sensitive"] = bool(field["type"] == "password" or SENSITIVE_FIELD.search(
                " ".join(str(field.get(k, "")) for k in ("name", "id", "label", "autocomplete", "placeholder"))))
        return {"url": page.url, "title": page.title()[:200], "http_status": status, "retrieved_at": iso(self.hub.clock()),
                "content": wrap("web", text[:max_chars], ref=page.url), "truncated": len(text) > max_chars,
                "fields": fields[:60], "links": [l for l in links if str(l["url"]).startswith("http")][:25],
                "captcha_detected": captcha, "injection_warning": bool(injection_signals(text)),
                "_links": [l["url"] for l in links]}

    def _field(self, page: Any, field: str) -> Any:
        info = next((f for f in page.evaluate(FORMS_JS)
                     if field in (str(f["index"]), f["name"], f["id"], f["label"], f["placeholder"], f["text"])
                     and field != ""), None)
        if info is None:
            raise ToolError("field_not_found")
        if info["type"] == "password" or SENSITIVE_FIELD.search(" ".join(str(info.get(k, "")) for k in
                                                                         ("name", "id", "label", "autocomplete", "placeholder"))):
            raise ToolError("sensitive_field_refused")
        return page.locator("input,textarea,select,button").nth(int(info["index"])), info

    def fill(self, field: str, value: str) -> dict[str, Any]:
        def task() -> dict[str, Any]:
            if self._page is None:
                raise ToolError("no_page_open")
            locator, info = self._field(self._page, field)
            if info["tag"] == "select":
                locator.select_option(label=value)
            else:
                locator.fill(value)
            current = locator.input_value() if info["tag"] in ("input", "textarea", "select") else None
            return {"field": info["label"] or info["name"] or info["id"], "verified": current == value if current is not None else None}

        return self._effect("fill", field, task)

    def click(self, field: str) -> dict[str, Any]:
        def task() -> dict[str, Any]:
            if self._page is None:
                raise ToolError("no_page_open")
            locator, info = self._field(self._page, field)
            if info["type"] == "submit" or (info["tag"] == "button" and info["form"] >= 0 and info["type"] in ("", "submit")):
                raise ToolError("use_submit_form_tool")
            before = self._page.url
            locator.click()
            self._page.wait_for_load_state("domcontentloaded")
            return {"clicked": info["text"] or info["label"] or info["name"], "url_before": before, "url_after": self._page.url}

        return self._effect("click", field, task)

    def submit(self, form_index: int) -> dict[str, Any]:
        def task() -> dict[str, Any]:
            if self._page is None:
                raise ToolError("no_page_open")
            count = self._page.evaluate("() => document.forms.length")
            if not 0 <= form_index < count:
                raise ToolError("form_not_found")
            before = self._page.url
            with self._page.expect_navigation(wait_until="domcontentloaded", timeout=20_000):
                self._page.evaluate("(i) => { const f = document.forms[i]; f.requestSubmit ? f.requestSubmit() : f.submit(); }",
                                    form_index)
            return {"submitted_form": form_index, "url_before": before, "url_after": self._page.url,
                    "verified": self._page.url != before}

        return self._effect("submit", f"form {form_index}", task)

    def current_url(self) -> str | None:
        return self._page.url if self._page is not None else None
