"""0.6.0 screen awareness and screen privacy (spec Phase C).

Capture runs against a FAKE capture backend (the build workspace has no Windows desktop); OCR is real Tesseract
where installed. Window lists come from the simulated desktop (MockDesktop). Real multi-monitor capture and
Windows UI Automation remain manual Windows tests (MAN items in docs/ACCEPTANCE.md).
"""

from __future__ import annotations

import shutil
import time
from pathlib import Path
from typing import Any

import pytest
from PIL import Image, ImageDraw, ImageFont

from tests.docfixtures import font_path
from tests.v3helpers import V3, Script, call, text

HAS_TESSERACT = shutil.which("tesseract") is not None


class Ctx:
    run_id = None
    request_id = None
    cancel = None


def font(size: int = 34) -> Any:
    return ImageFont.truetype(font_path(), size) if font_path() else ImageFont.load_default()


class FakeScreen:
    """Virtual screen of two monitors: secondary at x=-1600 (left of the primary), primary at 0..1920.
    Records the boxes it was asked for; draws the given texts at absolute virtual-screen positions."""

    def __init__(self) -> None:
        self.calls: list[Any] = []
        self.texts: list[tuple[int, int, str]] = [(80, 120, "Project status: everything fine")]
        self.boxes: list[tuple[int, int, int, int]] = []

    def monitors(self) -> list[dict[str, Any]]:
        return [{"name": "\\\\.\\DISPLAY1", "primary": True, "left": 0, "top": 0, "width": 1920, "height": 1080},
                {"name": "\\\\.\\DISPLAY2", "primary": False, "left": -1600, "top": 0, "width": 1600, "height": 900}]

    def __call__(self, bbox: Any) -> Image.Image:
        self.calls.append(bbox)
        x0, y0, w, h = bbox if bbox is not None else (-1600, 0, 3520, 1080)
        img = Image.new("RGB", (w, h), "white")
        draw = ImageDraw.Draw(img)
        for x, y, line in self.texts:
            draw.text((x - x0, y - y0), line, fill="black", font=font())
        for bx, by, bw, bh in self.boxes:
            draw.rectangle([bx - x0, by - y0, bx - x0 + bw, by - y0 + bh], fill=(30, 90, 200))
        return img


def env_with(tmp_path: Path, screen: FakeScreen | None = None, provider: Any = None, **kw: Any) -> tuple[V3, FakeScreen]:
    screen = screen or FakeScreen()
    env = V3(tmp_path, provider, capture=screen, **kw)
    return env, screen


def black(img: Image.Image, x: int, y: int) -> bool:
    return img.convert("RGB").getpixel((x, y)) == (0, 0, 0)


def stored(env: V3, shot_id: str) -> Image.Image:
    import io

    return Image.open(io.BytesIO(env.hub.vision.image_bytes(shot_id, max_px=8000)))


# ------------------------------------------------------------------ monitors and targets
def test_monitor_list_and_capture_of_the_left_monitor_uses_virtual_coordinates(tmp_path: Path) -> None:
    env, screen = env_with(tmp_path)
    mons = env.b.get("/api/screen/monitors").json()["monitors"]
    assert [m["index"] for m in mons] == [0, 1] and mons[0]["primary"] is True
    assert mons[1]["left"] == -1600
    shot = env.hub.vision.capture(Ctx(), "monitor", monitor=1)
    assert screen.calls[-1] == (-1600, 0, 1600, 900)
    assert shot["monitor"]["index"] == 1 and (shot["width"], shot["height"]) == (1600, 900)
    with pytest.raises(Exception) as info:
        env.hub.vision.capture(Ctx(), "monitor", monitor=5)
    assert str(info.value) == "monitor_not_found"
    response = env.post("/api/screen/capture", {"target": "monitor", "monitor": 7})
    assert response.status_code == 404 and response.json()["error"]["code"] == "monitor_not_found"


def test_named_window_is_captured_by_its_rectangle(tmp_path: Path) -> None:
    env, screen = env_with(tmp_path)
    shot = env.hub.vision.capture(Ctx(), "window", window_ref="Inbox")
    assert screen.calls[-1] == (0, 0, 1200, 800)
    assert shot["window"] == {"title": "Inbox - Mail", "app": "olk.exe"}
    with pytest.raises(Exception) as info:
        env.hub.vision.capture(Ctx(), "window", window_ref="no such window")
    assert str(info.value) == "window_not_found"


# ------------------------------------------------------------------ privacy: excluded apps, sensitive regions
@pytest.mark.skipif(not HAS_TESSERACT, reason="Tesseract not installed")
def test_excluded_app_is_refused_as_a_window_and_blacked_out_before_ocr(tmp_path: Path) -> None:
    env, screen = env_with(tmp_path)
    screen.texts.append((60, 300, "Inbox SECRETPLAN quarterly"))  # inside the mail window (0,0,1200,800)
    screen.texts.append((1300, 950, "Visible note outside"))
    saved = env.b.client.put("/api/screen/privacy", json={"excluded_apps": ["OLK.exe", "keepass.exe"]},
                             headers=env.b.headers()).json()
    assert saved["excluded_apps"] == ["olk.exe"]  # normalized; keepass is already protected by default
    assert "keepass.exe" in saved["protected_apps"]
    refused = env.post("/api/screen/capture", {"target": "window", "window": "Inbox"})
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "protected_window"
    shot = env.hub.vision.capture(Ctx(), "screen")
    assert shot["excluded_apps_hidden"] == 1 and shot["exclusion_check"] == "done"
    assert "SECRETPLAN" not in shot["text"] and "Visible note" in shot["text"]
    img = stored(env, shot["shot_id"])
    # the virtual screen starts at x=-1600: the mail window (0,0) is at image x=1600
    assert black(img, 1600 + 600, 400) and not black(img, 1600 + 1500, 1000)


@pytest.mark.skipif(not HAS_TESSERACT, reason="Tesseract not installed")
def test_sensitive_region_is_always_blacked_out_and_never_read(tmp_path: Path) -> None:
    env, screen = env_with(tmp_path)
    screen.texts.append((1300, 600, "Balance 98765 EUR"))
    response = env.b.client.put("/api/screen/privacy", json={"sensitive_regions": [
        {"x": 1250, "y": 560, "w": 600, "h": 120, "label": "banking widget"}]}, headers=env.b.headers())
    assert response.status_code == 200
    shot = env.hub.vision.capture(Ctx(), "monitor", monitor=0)
    assert "98765" not in shot["text"] and "Project status" in shot["text"]
    assert black(stored(env, shot["shot_id"]), 1300, 620)
    assert shot["redactions"] >= 1
    bad = env.b.client.put("/api/screen/privacy", json={"sensitive_regions": [{"x": 0, "y": 0, "w": 0, "h": 5}]},
                           headers=env.b.headers())
    assert bad.status_code == 422


def test_without_a_window_list_the_exclusion_check_is_reported_as_unavailable(tmp_path: Path) -> None:
    env, _ = env_with(tmp_path, desktop_backend="off")
    shot = env.hub.vision.capture(Ctx(), "screen")
    assert shot["exclusion_check"] == "unavailable"


# ------------------------------------------------------------------ description and comparison
@pytest.mark.skipif(not HAS_TESSERACT, reason="Tesseract not installed")
def test_structured_local_description_lists_ui_text_errors_and_dialogs(tmp_path: Path) -> None:
    env, screen = env_with(tmp_path)
    screen.texts = [(120, 100, "Traceback (most recent call last):"), (120, 150, '  File "main.py", line 3'),
                    (120, 200, "ZeroDivisionError: division by zero")]
    env.hub.desktop.backend.dialog_list = [{"title": "Save changes?", "process": "Code.exe", "text": "Save main.py?"}]
    shot = env.hub.vision.capture(Ctx(), "active_window")  # the mock VS Code window
    summary = shot["summary"]
    assert summary["window"]["app"] == "Code.exe" and summary["source"].startswith("local")
    assert "Run Python File" in summary["ui"].get("buttons", [])
    assert summary["errors"][0]["type"] == "ZeroDivisionError"
    assert summary["dialogs"][0]["title"] == "Save changes?" and summary["attention"] is True


@pytest.mark.skipif(not HAS_TESSERACT, reason="Tesseract not installed")
def test_comparison_finds_the_changed_region_new_text_and_new_errors(tmp_path: Path) -> None:
    env, screen = env_with(tmp_path)
    before = env.hub.vision.capture(Ctx(), "monitor", monitor=0)
    screen.boxes.append((1400, 700, 300, 200))
    screen.texts.append((100, 500, "ValueError: invalid literal"))
    after = env.hub.vision.capture(Ctx(), "monitor", monitor=0)
    diff = env.post("/api/screen/compare", {"before": before["shot_id"], "after": after["shot_id"]}).json()
    assert diff["changed"] and 0 < diff["changed_percent"] < 20 and diff["same_area"]
    x, y, w, h = diff["regions"][0] if diff["regions"][0][0] > 1000 else diff["regions"][1]
    assert abs(x - 1400) < 80 and abs(y - 700) < 80 and abs(w - 300) < 120 and abs(h - 200) < 120
    assert any("ValueError" in line for line in diff["text_added"])
    assert diff["new_errors"][0]["type"] == "ValueError"
    same = env.hub.vision.compare(after["shot_id"], after["shot_id"])
    assert same["changed"] is False and same["regions"] == []


# ------------------------------------------------------------------ owner-started screen watch
def wait_until(predicate: Any, seconds: float = 10.0) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline and not predicate():
        time.sleep(0.02)


def test_watch_reports_a_change_keeps_nothing_on_disk_and_is_audited(tmp_path: Path) -> None:
    env, screen = env_with(tmp_path)
    watch = env.hub.vision.watch
    frames = {"n": 0}

    def tick(_s: float) -> None:
        frames["n"] += 1
        if frames["n"] == 3:
            screen.boxes.append((300, 300, 400, 300))  # something appears on the third frame

    watch._sleep = tick
    started = env.post("/api/screen/watch", {"target": "monitor", "monitor": 0, "until": "change",
                                               "interval_s": 1, "duration_s": 60}).json()
    assert started["watching"] is True and started["stored_frames"] == 0
    assert env.post("/api/screen/watch", {"until": "change"}).json()["error"]["code"] == "watch_already_running"
    wait_until(lambda: not watch.state["watching"])
    result = env.b.get("/api/screen/watch").json()
    assert result["result"]["reason"] == "triggered" and result["result"]["changed_percent"] > 1
    assert not list((tmp_path / "data" / "screens").glob("*.png"))  # frames were never written
    events = [(e["event_type"], e["status"]) for e in env.b.get("/api/audit").json()["events"]]
    assert ("screen_watch", "started") in events and ("screen_watch", "triggered") in events


@pytest.mark.skipif(not HAS_TESSERACT, reason="Tesseract not installed")
def test_watch_until_an_error_appears(tmp_path: Path) -> None:
    env, screen = env_with(tmp_path)
    watch = env.hub.vision.watch
    count = {"n": 0}

    def tick(_s: float) -> None:
        count["n"] += 1
        if count["n"] == 2:
            screen.texts.append((100, 400, "PermissionError: access denied"))

    watch._sleep = tick
    watch.start(target="monitor", monitor=0, until="error", interval_s=1, duration_s=60)
    wait_until(lambda: not watch.state["watching"], 30)
    assert watch.state["result"]["reason"] == "triggered"
    assert watch.state["result"]["errors"][0]["type"] == "PermissionError"


def test_owner_stops_the_watch_through_the_api(tmp_path: Path) -> None:
    env, _ = env_with(tmp_path)
    watch = env.hub.vision.watch
    watch._sleep = lambda _s: time.sleep(0.02)
    assert env.post("/api/screen/watch", {"until": "change", "duration_s": 600}).status_code == 200
    assert env.b.get("/api/capabilities").json()["vision"]["watching"] is True
    stopped = env.b.client.delete("/api/screen/watch", headers=env.b.headers())
    assert stopped.status_code == 200 and stopped.json()["watching"] is False
    assert stopped.json()["result"]["reason"] == "stopped_by_owner"
    assert env.b.get("/api/capabilities").json()["vision"]["watching"] is False


def test_watch_obeys_the_mode_policy_and_stops_when_the_mode_turns_it_off(tmp_path: Path) -> None:
    env, _ = env_with(tmp_path)
    watch = env.hub.vision.watch
    watch._sleep = lambda _s: time.sleep(0.05)
    profile = env.post("/api/modes/profiles", {"name": "quiet", "base": "light",
                                               "overrides": {"screen_monitoring": "off"}})
    assert profile.status_code == 200, profile.text
    env.watch_started = env.post("/api/screen/watch", {"until": "change", "duration_s": 600}).json()
    assert watch.state["watching"] is True
    assert env.b.client.put("/api/modes/current", json={"mode": "quiet"}, headers=env.b.headers()).status_code == 200
    wait_until(lambda: not watch.state["watching"])
    assert watch.state["result"]["reason"] == "mode_disallows"
    refused = env.post("/api/screen/watch", {"until": "change"})
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "screen_monitoring_off"


def test_emergency_stop_ends_the_watch(tmp_path: Path) -> None:
    env, _ = env_with(tmp_path)
    watch = env.hub.vision.watch
    watch._sleep = lambda _s: time.sleep(0.02)
    watch.start(until="change", duration_s=600)
    env.hub.stop.trigger("test") if hasattr(env.hub.stop, "trigger") else env.post("/api/stop", {})
    wait_until(lambda: not watch.state["watching"])
    assert watch.state["result"]["reason"] in ("emergency_stop", "error:emergency_stop_active")


# ------------------------------------------------------------------ private mode and the model's tools
def test_private_mode_hides_cloud_screenshot_analysis_without_an_approval_card(tmp_path: Path) -> None:
    provider = Script(call("analyze_screenshot", shot_id="shot_0123456789ab", question="What is shown?"),
                      text("I cannot send screenshots in private mode."))
    env, _ = env_with(tmp_path, provider=provider)
    assert env.b.client.put("/api/modes/current", json={"mode": "private"}, headers=env.b.headers()).status_code == 200
    action = env.b.ok("look at my screen with the cloud")["actions"][0]
    assert action["status"] in ("denied", "error") and action["error_code"] == "blocked_by_private_mode"
    assert "approval" not in action or not action["approval"]


def test_model_can_compare_screenshots_and_list_monitors(tmp_path: Path) -> None:
    env, screen = env_with(tmp_path)
    first = env.hub.vision.capture(Ctx(), "monitor", monitor=0)
    screen.boxes.append((100, 100, 500, 400))
    second = env.hub.vision.capture(Ctx(), "monitor", monitor=0)
    env.app.state.services.providers._override = Script(
        call("list_monitors"), call("compare_screenshots", before=first["shot_id"], after=second["shot_id"]),
        text("Something changed at the top left."))
    actions = env.b.ok("what changed on my screen?")["actions"]
    assert actions[0]["status"] == "ok", actions[0]
    assert actions[0]["result"]["count"] == 2
    assert actions[1]["status"] == "ok" and actions[1]["result"]["changed"] is True
