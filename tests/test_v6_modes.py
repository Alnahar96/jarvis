"""0.6.0 Phase A: hardware detection, six operating modes, custom profiles, Auto (spec sections 3-5, scenario 11)."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import pytest

from app.config import Settings
from app.hardware import HardwareDetector, parse_nvidia_smi, parse_powercfg, parse_xrandr
from app.modes import BUILTIN_MODES, MODES, ModeError
from tests.v3helpers import V3


def put(env: V3, path: str, body: dict[str, Any]):
    return env.b.client.put(path, json=body, headers=env.b.headers())


def post(env: V3, path: str, body: dict[str, Any] | None = None):
    return env.b.client.post(path, json=body or {}, headers=env.b.headers())


# ====================================================================== hardware
def test_hardware_profile_reports_every_section_with_its_source_and_certainty(tmp_path: Path) -> None:
    env = V3(tmp_path)
    started = time.monotonic()
    profile = env.b.get("/api/system/hardware").json()
    assert time.monotonic() - started < 5
    for section in ("os", "cpu", "memory", "gpus", "cuda", "backends", "storage", "power", "network",
                    "displays", "audio"):
        assert profile[section]["status"] in ("detected", "tested", "not_detected", "unavailable", "error"), section
        assert profile[section]["source"], section
    assert profile["cpu"]["value"]["logical_cores"] >= 1 and profile["memory"]["value"]["total_mb"] > 0
    # this machine has no NVIDIA driver: CUDA is never claimed
    assert profile["cuda"]["value"]["usable"] is False
    assert profile["audio"]["status"] == "unavailable"  # until the dashboard reports devices


def test_gpu_acceleration_is_only_usable_when_a_library_tested_it(tmp_path: Path) -> None:
    smi = "NVIDIA GeForce RTX 4070, 12282, 512, 560.94\n"

    def runner(args: list[str], timeout: float) -> str | None:
        if args[0] == "nvidia-smi":
            return "GPU 0: NVIDIA GeForce RTX 4070 (UUID: x)\n" if "-L" in args else smi
        return None

    import types

    detector = HardwareDetector(types.SimpleNamespace(data_dir=str(tmp_path)), runner=runner, system="Linux")
    profile = detector.profile()
    assert profile["gpus"]["value"][0] == {"name": "NVIDIA GeForce RTX 4070", "vendor": "NVIDIA",
                                           "dedicated_mb": 12282, "used_mb": 512, "driver": "560.94",
                                           "source": "nvidia-smi"}
    cuda = profile["cuda"]
    assert cuda["value"]["driver_present"] is True and cuda["value"]["usable"] is False
    assert cuda["status"] == "detected" and "no library has used CUDA" in cuda["note"]


def test_parsers_with_sample_output() -> None:
    assert parse_nvidia_smi("Tesla T4, 15360, 0, 535.104.05\nbad line\n")[0]["dedicated_mb"] == 15360
    assert parse_powercfg("Power Scheme GUID: 381b4222-f694-41f0-9685-ff5bb260df2e  (Balanced)") == "Balanced"
    assert parse_powercfg("GUID des Energieschemas: 381b4222-f694-41f0-9685-ff5bb260df2e  (Ausbalanciert)") \
        == "Ausbalanciert"
    displays = parse_xrandr("Screen 0: minimum 8 x 8\neDP-1 connected primary 1920x1080+0+0 (normal) 344mm\n"
                            "HDMI-1 connected 2560x1440+1920+0 (normal)\nDP-2 disconnected (normal)\n")
    assert [(d["name"], d["width"], d["primary"]) for d in displays] == [("eDP-1", 1920, True), ("HDMI-1", 2560, False)]


def test_a_failing_probe_is_reported_not_fatal(tmp_path: Path) -> None:
    import types

    detector = HardwareDetector(types.SimpleNamespace(data_dir=str(tmp_path)), runner=lambda a, t: None,
                                system="Windows")  # winreg does not exist here: the Windows probes fail
    profile = detector.profile()
    assert profile["cpu"]["status"] == "error" and profile["memory"]["status"] == "detected"


def test_browser_reports_audio_devices_and_screen(tmp_path: Path) -> None:
    env = V3(tmp_path)
    response = post(env, "/api/system/client", {"audio_inputs": 2, "audio_outputs": 1, "labels_visible": True,
                                                "input_labels": ["Mikrofon (Realtek)" * 10, "Headset"],
                                                "screen": {"width": 1920, "height": 1080, "dpr": 1.25}})
    assert response.status_code == 200
    profile = env.b.get("/api/system/hardware").json()
    assert profile["audio"]["value"]["inputs"] == 2 and len(profile["audio"]["value"]["input_labels"][0]) == 80
    assert profile["displays"]["source"] == "browser" and profile["displays"]["value"][0]["scale"] == 1.25
    bad = env.b.client.post("/api/system/client", json={"audio_inputs": 2}, headers={"Origin": "http://x"})
    assert bad.status_code == 403  # mutations need the page's CSRF token


def test_sampling_is_cheap(tmp_path: Path) -> None:
    env = V3(tmp_path)
    started = time.monotonic()
    for _ in range(20):
        sample = env.hub.hardware.sample()
    assert (time.monotonic() - started) / 20 < 0.05
    assert {"cpu_percent", "ram_available_mb", "ram_used_percent", "jarvis_rss_mb"} <= set(sample)


# ====================================================================== modes
def test_six_modes_and_a_comparison_are_offered(tmp_path: Path) -> None:
    env = V3(tmp_path)
    state = env.b.get("/api/modes").json()
    assert [m["name"] for m in state["modes"]][:6] == list(MODES)
    assert state["current"] == "light" and {r["mode"] for r in state["comparison"]} == set(BUILTIN_MODES)
    private = next(r for r in state["comparison"] if r["mode"] == "private")
    assert private["cloud_ai"] is False and private["web"] is False


def test_switching_applies_the_resource_policy_at_once(tmp_path: Path) -> None:
    env = V3(tmp_path)
    watcher = env.hub.extras["watcher"]
    watcher.enabled = True  # as after app start
    response = put(env, "/api/modes/current", {"mode": "eco"})
    assert response.status_code == 200, response.text
    assert env.settings.watch_interval_s == 0 and not watcher.running()  # Eco: no background indexing
    assert env.hub.resources.slots.capacity == 1 and env.hub.resources.paused_background
    put(env, "/api/modes/current", {"mode": "power"})
    assert env.settings.watch_interval_s == 300 and env.settings.isolated_memory_mb == 4096
    assert env.hub.resources.slots.capacity == 3 and watcher.running()
    watcher.stop()


def test_explicit_settings_win_over_modes(tmp_path: Path) -> None:
    env = V3(tmp_path, watch_interval_s=1234)
    put(env, "/api/modes/current", {"mode": "power"})
    assert env.settings.watch_interval_s == 1234 and env.settings.isolated_memory_mb == 4096
    assert "watch_interval_s" in env.b.get("/api/modes").json()["explicit_settings"]


def test_mode_and_custom_profiles_survive_a_restart(tmp_path: Path) -> None:
    env = V3(tmp_path)
    assert post(env, "/api/modes/profiles", {"name": "uni", "label": "University", "base": "hybrid",
                                             "overrides": {"max_concurrent_runs": 1, "watch_interval_s": 600}}
                ).status_code == 200
    put(env, "/api/modes/current", {"mode": "uni"})
    again = V3(tmp_path)  # same data directory
    state = again.b.get("/api/modes").json()
    assert state["current"] == "uni" and state["effective"]["resources"]["watch_interval_s"] == 600
    assert again.settings.watch_interval_s == 600


def test_legacy_standard_profile_is_hybrid(tmp_path: Path) -> None:
    env = V3(tmp_path, profile="standard")
    assert env.hub.modes.current == "hybrid"


def test_switching_modes_never_changes_permissions(tmp_path: Path) -> None:
    """Scenario 11: every mode, including Auto and Private, leaves scopes, tool rules and folders untouched."""
    env = V3(tmp_path)
    env.folder("uni")
    env.scope("FILE_WRITE", "allow")

    def snapshot() -> dict[str, list[tuple]]:
        with env.hub.db.read() as conn:
            return {t: [tuple(r) for r in conn.execute(f"SELECT * FROM {t} ORDER BY 1")]  # noqa: S608
                    for t in ("permission_scopes", "tool_permissions", "authorized_folders")}

    before = snapshot()
    for mode in [*MODES, "light"]:
        assert put(env, "/api/modes/current", {"mode": mode}).status_code == 200
        assert snapshot() == before, mode


def test_custom_profiles_are_validated(tmp_path: Path) -> None:
    env = V3(tmp_path)
    cases = {
        "unknown setting": {"name": "a1", "base": "light", "overrides": {"fly": True}},
        "out of range": {"name": "a2", "base": "light", "overrides": {"max_concurrent_runs": 99}},
        "bad choice": {"name": "a3", "base": "light", "overrides": {"gpu": "always"}},
        "built-in name": {"name": "eco", "base": "light", "overrides": {}},
        "unknown base": {"name": "a4", "base": "turbo", "overrides": {}},
    }
    for label, body in cases.items():
        assert post(env, "/api/modes/profiles", body).status_code == 422, label
    relax = post(env, "/api/modes/profiles", {"name": "p1", "base": "private", "overrides": {"cloud_ai": True}})
    assert relax.status_code == 422 and relax.json()["error"]["code"] == "privacy_cannot_be_relaxed"
    tighter = post(env, "/api/modes/profiles", {"name": "p2", "base": "light", "overrides": {"web": False}})
    assert tighter.status_code == 200 and tighter.json()["privacy"]["web"] is False
    assert env.b.client.delete("/api/modes/profiles/p2", headers=env.b.headers()).status_code == 200


# ====================================================================== auto
def _profile(ram_gb: float, cores: int, *, battery: bool = False, saver: bool = False, cuda: bool = False
             ) -> dict[str, Any]:
    return {"memory": {"value": {"total_mb": int(ram_gb * 1024)}}, "cpu": {"value": {"logical_cores": cores}},
            "power": {"value": {"has_battery": battery, "battery_saver": saver}},
            "cuda": {"value": {"usable": cuda}}, "backends": {"value": {}}}


@pytest.mark.parametrize("profile,sample,expected", [
    (_profile(16, 4), {"ram_available_mb": 9000, "cpu_percent": 10}, "light"),       # the owner's laptop
    (_profile(16, 4, battery=True), {"ram_available_mb": 9000, "charging": False, "battery_percent": 25}, "eco"),
    (_profile(16, 4, saver=True), {"ram_available_mb": 9000}, "eco"),
    (_profile(6, 4), {"ram_available_mb": 3000}, "eco"),
    (_profile(32, 16), {"ram_available_mb": 20000, "cpu_percent": 5}, "hybrid"),
    (_profile(32, 16, cuda=True), {"ram_available_mb": 20000, "cpu_percent": 5}, "power"),
    (_profile(32, 16, cuda=True), {"ram_available_mb": 20000, "cpu_percent": 95}, "hybrid"),  # busy: one lighter
    (_profile(32, 16), {"ram_available_mb": 800}, "eco"),
])
def test_auto_recommendation(tmp_path: Path, profile: dict, sample: dict, expected: str) -> None:
    env = V3(tmp_path)
    choice, reasons = env.hub.modes.recommend(profile, sample)
    assert choice == expected and reasons


def test_auto_never_changes_privacy_and_never_touches_private(tmp_path: Path) -> None:
    env = V3(tmp_path)
    put(env, "/api/modes/base-privacy", {"cloud_ai": True, "web": False, "external_audio": False,
                                         "cloud_vision": False, "model_download": True, "network_check": True})
    put(env, "/api/modes/current", {"mode": "auto"})
    effective = env.b.get("/api/modes").json()["effective"]
    assert effective["privacy"]["web"] is False and effective["privacy"]["external_audio"] is False
    for chosen in ("eco", "power"):  # whatever Auto picks, the owner's privacy settings stay
        env.hub.modes._auto_choice = chosen
        assert env.hub.modes.effective().privacy.web is False
    with pytest.raises(ModeError):
        env.hub.modes.select("private", by="auto")
    put(env, "/api/modes/current", {"mode": "private"})
    with pytest.raises(ModeError):
        env.hub.modes.select("light", by="auto")  # leaving Private is manual
    assert env.hub.modes.current == "private"


def test_auto_does_not_flap(tmp_path: Path) -> None:
    env = V3(tmp_path)
    now = [1000.0]
    env.hub.modes._clock = lambda: now[0]
    put(env, "/api/modes/current", {"mode": "auto"})
    modes = env.hub.modes
    modes.recommend = lambda profile=None, sample=None: ("eco", ["busy"])  # type: ignore[method-assign]
    now[0] += 10
    assert modes.evaluate_auto() != "eco" or modes._auto_since == 1000.0  # within the dwell time: unchanged
    now[0] += 400
    assert modes.evaluate_auto() == "eco"
    assert modes.history[-1]["to"] == "auto:eco" and modes.history[-1]["by"] == "auto"


def test_profile_setting_accepts_the_new_mode_names() -> None:
    for name in (*MODES, "standard"):
        assert Settings(_env_file=None, profile=name).profile == name
