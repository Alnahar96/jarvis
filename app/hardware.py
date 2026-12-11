"""Hardware capability detection and lightweight resource sampling (0.6.0, spec section 3).

Two parts:
- `profile()`: what the machine HAS (OS, CPU, RAM, GPUs, CUDA, inference backends, storage, power, network
  interfaces, displays, audio devices). Detected once on first use and cached; refreshed only on request.
- `sample()`: what it is DOING now (CPU load, free RAM, memory pressure, battery, this process). A few psutil calls,
  no subprocesses - cheap enough for the resource manager's interval.

Every item says where it came from (`source`) and how sure it is (`status`): "detected", "tested" (a library
actually used the device, e.g. ctranslate2 enumerated CUDA devices), "not_detected", "unavailable" (no way to check
on this OS / without an optional package) or "error". GPU acceleration is never reported as usable unless tested.

Windows probes use only the standard library (registry via winreg, ctypes for displays and power status,
`powercfg`), plus `nvidia-smi` when an NVIDIA driver installed it. They are written against documented APIs but have
NOT run on Windows in the build environment; their parsers are tested with sample output.
Audio devices are reported by the dashboard (the browser owns the microphone); the server has no portable way to
list them without extra packages.
"""

from __future__ import annotations

import importlib.util
import logging
import os
import platform
import re
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from typing import Any

log = logging.getLogger("jarvis.hardware")

Runner = Callable[[list[str], float], str | None]


def run_command(args: list[str], timeout: float) -> str | None:
    """Run a fixed, read-only system command (never user input). None if missing, failing or slow."""
    exe = shutil.which(args[0])
    if exe is None:
        return None
    try:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        done = subprocess.run([exe, *args[1:]], capture_output=True, text=True, timeout=timeout,  # noqa: S603
                              check=False, creationflags=flags)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout if done.returncode == 0 else None


def item(value: Any, source: str, status: str = "detected", **extra: Any) -> dict[str, Any]:
    return {"value": value, "source": source, "status": status, **extra}


def _missing(source: str, why: str) -> dict[str, Any]:
    return {"value": None, "source": source, "status": "unavailable", "reason": why}


# ---------------------------------------------------------------------- parsers (tested with sample output)
def parse_nvidia_smi(text: str) -> list[dict[str, Any]]:
    """`nvidia-smi --query-gpu=name,memory.total,memory.used,driver_version --format=csv,noheader,nounits`."""
    gpus = []
    for line in (text or "").splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 4 or not parts[0]:
            continue
        try:
            total, used = int(float(parts[1])), int(float(parts[2]))
        except ValueError:
            continue
        gpus.append({"name": parts[0], "vendor": "NVIDIA", "dedicated_mb": total, "used_mb": used,
                     "driver": parts[3], "source": "nvidia-smi"})
    return gpus


def parse_powercfg(text: str) -> str | None:
    """`powercfg /getactivescheme` -> 'Power Scheme GUID: 381b4222-... (Balanced)' (localized names)."""
    match = re.search(r"\(([^()]+)\)\s*$", (text or "").strip())
    return match.group(1).strip() if match else None


def parse_xrandr(text: str) -> list[dict[str, Any]]:
    """`xrandr --query`: connected outputs with their current mode and position."""
    displays = []
    for line in (text or "").splitlines():
        match = re.match(r"^(\S+) connected( primary)? (\d+)x(\d+)\+(-?\d+)\+(-?\d+)", line)
        if match:
            displays.append({"name": match.group(1), "primary": bool(match.group(2)),
                             "width": int(match.group(3)), "height": int(match.group(4)),
                             "left": int(match.group(5)), "top": int(match.group(6)), "dpi": None,
                             "source": "xrandr"})
    return displays


def vendor_of(name: str) -> str:
    low = (name or "").lower()
    for key, vendor in (("nvidia", "NVIDIA"), ("geforce", "NVIDIA"), ("quadro", "NVIDIA"), ("radeon", "AMD"),
                        ("amd", "AMD"), ("intel", "Intel"), ("apple", "Apple"), ("qualcomm", "Qualcomm"),
                        ("adreno", "Qualcomm"), ("arm", "ARM")):
        if key in low:
            return vendor
    return "unknown"


# ---------------------------------------------------------------------- detector
class HardwareDetector:
    def __init__(self, settings: Any, *, runner: Runner = run_command, system: str | None = None,
                 clock: Callable[[], float] = time.time, ollama_probe: Callable[[], dict[str, Any]] | None = None
                 ) -> None:
        self.settings = settings
        self._run = runner
        self.system = system or platform.system()
        self._clock = clock
        self._profile: dict[str, Any] | None = None
        self._client: dict[str, Any] | None = None
        self._lock = threading.Lock()
        self._ollama_probe = ollama_probe
        try:
            import psutil

            self._psutil: Any = psutil
            psutil.cpu_percent(None)  # prime: the first reading is always 0.0
        except ImportError:  # pragma: no cover - psutil is a core dependency
            self._psutil = None

    # ------------------------------------------------------------------ static profile
    def profile(self, *, refresh: bool = False) -> dict[str, Any]:
        with self._lock:
            if self._profile is None or refresh:
                started = time.monotonic()
                self._profile = {
                    "detected_at": self._clock(),
                    "os": self._os(), "cpu": self._cpu(), "memory": self._memory(), "gpus": self._gpus(),
                    "cuda": self._cuda(), "backends": self._backends(), "storage": self._storage(),
                    "power": self._power(), "network": self._network(), "displays": self._displays(),
                }
                self._profile["detect_seconds"] = round(time.monotonic() - started, 2)
            out = dict(self._profile)
        out["audio"] = self._audio()
        if self._client and self._client.get("screen") and out["displays"]["status"] != "detected":
            out["displays"] = item([self._client["screen"]], "browser", "detected",
                                   note="the browser's screen only (the server could not enumerate displays)")
        return out

    def _probe(self, name: str, fn: Callable[[], dict[str, Any]]) -> dict[str, Any]:
        try:
            return fn()
        except Exception as exc:  # noqa: BLE001 - one failing probe never breaks the profile
            log.debug("hardware probe %s failed: %s", name, exc)
            return {"value": None, "source": name, "status": "error", "reason": f"{type(exc).__name__}"}

    def _os(self) -> dict[str, Any]:
        return item({"system": self.system, "release": platform.release(), "version": platform.version(),
                     "machine": platform.machine(), "python": platform.python_version(),
                     "bits": 64 if sys.maxsize > 2**32 else 32}, "platform")

    def _cpu(self) -> dict[str, Any]:
        def detect() -> dict[str, Any]:
            model, source = None, "platform"
            if self.system == "Windows":
                import winreg  # type: ignore[import-not-found]

                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                                    r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as key:
                    model = str(winreg.QueryValueEx(key, "ProcessorNameString")[0]).strip()
                source = "registry"
            elif os.path.exists("/proc/cpuinfo"):
                with open("/proc/cpuinfo", encoding="utf-8", errors="replace") as fh:
                    for line in fh:
                        if line.lower().startswith(("model name", "hardware", "processor\t: arm")):
                            model = line.split(":", 1)[1].strip()
                            break
                source = "/proc/cpuinfo"
            model = model or platform.processor() or None
            ps = self._psutil
            freq = ps.cpu_freq() if ps is not None else None
            return item({"model": model, "vendor": vendor_of(model or ""),
                         "physical_cores": ps.cpu_count(logical=False) if ps else os.cpu_count(),
                         "logical_cores": ps.cpu_count(logical=True) if ps else os.cpu_count(),
                         "max_mhz": round(freq.max) if freq and freq.max else None}, source)

        return self._probe("cpu", detect)

    def _memory(self) -> dict[str, Any]:
        ps = self._psutil
        if ps is None:
            return _missing("psutil", "psutil not installed")
        vm = ps.virtual_memory()
        return item({"total_mb": vm.total // 2**20}, "psutil")

    def _gpus(self) -> dict[str, Any]:
        def detect() -> dict[str, Any]:
            found: list[dict[str, Any]] = []
            smi = self._run(["nvidia-smi", "--query-gpu=name,memory.total,memory.used,driver_version",
                             "--format=csv,noheader,nounits"], 5.0)
            found += parse_nvidia_smi(smi or "")
            if self.system == "Windows":
                found += [g for g in self._windows_display_adapters()
                          if not any(g["name"] == n["name"] for n in found)]
            elif self.system == "Linux":
                found += [g for g in self._linux_drm() if not any(g["vendor"] == n["vendor"] for n in found)]
            if not found:
                return item([], "nvidia-smi/registry/sysfs", "not_detected")
            return item(found, "+".join(sorted({g["source"] for g in found})))

        return self._probe("gpus", detect)

    def _windows_display_adapters(self) -> list[dict[str, Any]]:
        import winreg  # type: ignore[import-not-found]

        base = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
        adapters = []
        for index in range(16):
            try:
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, rf"{base}\{index:04d}") as key:
                    name = str(winreg.QueryValueEx(key, "DriverDesc")[0])
                    memory = None
                    for value_name in ("HardwareInformation.qwMemorySize", "HardwareInformation.MemorySize"):
                        try:
                            raw = winreg.QueryValueEx(key, value_name)[0]
                            memory = int.from_bytes(raw, "little") if isinstance(raw, bytes) else int(raw)
                            break
                        except OSError:
                            continue
            except OSError:
                continue
            if "basic display" in name.lower() or "remote" in name.lower():
                continue
            adapters.append({"name": name, "vendor": vendor_of(name),
                             "dedicated_mb": memory // 2**20 if memory else None, "source": "registry"})
        return adapters

    def _linux_drm(self) -> list[dict[str, Any]]:
        vendors = {"0x10de": "NVIDIA", "0x1002": "AMD", "0x8086": "Intel"}
        out = []
        for card in sorted(os.listdir("/sys/class/drm")) if os.path.isdir("/sys/class/drm") else []:
            path = f"/sys/class/drm/{card}/device/vendor"
            if not re.fullmatch(r"card\d+", card) or not os.path.exists(path):
                continue
            with open(path, encoding="ascii") as fh:
                vid = fh.read().strip()
            out.append({"name": f"{vendors.get(vid, 'unknown')} GPU ({card})", "vendor": vendors.get(vid, "unknown"),
                        "dedicated_mb": None, "source": "sysfs"})
        return out

    def _cuda(self) -> dict[str, Any]:
        """CUDA is reported usable only if a library on this machine actually enumerated CUDA devices."""
        def detect() -> dict[str, Any]:
            driver = self._run(["nvidia-smi", "-L"], 5.0)
            tests: dict[str, Any] = {}
            if importlib.util.find_spec("ctranslate2") is not None:
                try:
                    import ctranslate2  # type: ignore[import-not-found]

                    tests["ctranslate2"] = int(ctranslate2.get_cuda_device_count())
                except Exception as exc:  # noqa: BLE001
                    tests["ctranslate2"] = f"error: {type(exc).__name__}"
            usable = any(isinstance(v, int) and v > 0 for v in tests.values())
            status = "tested" if usable else ("detected" if driver else "not_detected")
            return item({"driver_present": bool(driver), "devices_by_library": tests, "usable": usable},
                        "nvidia-smi+ctranslate2", status,
                        note=None if usable else ("NVIDIA driver found but no library has used CUDA yet"
                                                  if driver else "no NVIDIA driver"))

        return self._probe("cuda", detect)

    def _backends(self) -> dict[str, Any]:
        """Local inference backends present on this machine (installed packages are checked without importing)."""
        packages = {name: importlib.util.find_spec(module) is not None
                    for name, module in (("faster_whisper", "faster_whisper"), ("ctranslate2", "ctranslate2"),
                                         ("onnxruntime", "onnxruntime"), ("fastembed", "fastembed"),
                                         ("openwakeword", "openwakeword"), ("pystray", "pystray"))}
        ollama = self._probe("ollama", self._ollama_probe) if self._ollama_probe else _missing("ollama", "not probed")
        return item({"packages": packages, "ollama": ollama}, "importlib+ollama")

    def _storage(self) -> dict[str, Any]:
        def detect() -> dict[str, Any]:
            data_dir = str(getattr(self.settings, "data_dir", ".") or ".")
            os.makedirs(data_dir, exist_ok=True)
            usage = shutil.disk_usage(data_dir)
            return item({"data_volume_total_gb": round(usage.total / 2**30, 1),
                         "data_volume_free_gb": round(usage.free / 2**30, 1)}, "shutil")

        return self._probe("storage", detect)

    def _power(self) -> dict[str, Any]:
        def detect() -> dict[str, Any]:
            ps = self._psutil
            battery = ps.sensors_battery() if ps is not None and hasattr(ps, "sensors_battery") else None
            info: dict[str, Any] = {"has_battery": battery is not None,
                                    "battery_percent": round(battery.percent) if battery else None,
                                    "charging": bool(battery.power_plugged) if battery else None,
                                    "power_scheme": None, "battery_saver": None}
            source = "psutil"
            if self.system == "Windows":
                info["power_scheme"] = parse_powercfg(self._run(["powercfg", "/getactivescheme"], 3.0) or "")
                info["battery_saver"] = self._windows_battery_saver()
                source = "psutil+powercfg+GetSystemPowerStatus"
            elif self.system == "Linux":
                profile = self._run(["powerprofilesctl", "get"], 2.0)
                info["power_scheme"] = profile.strip() if profile else None
            return item(info, source)

        return self._probe("power", detect)

    @staticmethod
    def _windows_battery_saver() -> bool | None:
        import ctypes

        class SystemPowerStatus(ctypes.Structure):
            _fields_ = [("ACLineStatus", ctypes.c_byte), ("BatteryFlag", ctypes.c_byte),
                        ("BatteryLifePercent", ctypes.c_byte), ("SystemStatusFlag", ctypes.c_byte),
                        ("BatteryLifeTime", ctypes.c_ulong), ("BatteryFullLifeTime", ctypes.c_ulong)]

        status = SystemPowerStatus()
        if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(status)):  # type: ignore[attr-defined]
            return None
        return bool(status.SystemStatusFlag & 1)  # 1 = battery saver on (Windows 10+)

    def _network(self) -> dict[str, Any]:
        def detect() -> dict[str, Any]:
            ps = self._psutil
            stats = ps.net_if_stats() if ps is not None else {}
            up = sorted(name for name, s in stats.items() if s.isup and not name.lower().startswith(("lo", "loopback")))
            return item({"interfaces_up": len(up), "online_hint": bool(up)}, "psutil",
                        note="interfaces only; reachability is checked on request (never in private mode)")

        return self._probe("network", detect)

    def _displays(self) -> dict[str, Any]:
        def detect() -> dict[str, Any]:
            if self.system == "Windows":
                displays = self._windows_monitors()
                return item(displays, "EnumDisplayMonitors", "detected" if displays else "not_detected")
            if os.environ.get("DISPLAY"):
                displays = parse_xrandr(self._run(["xrandr", "--query"], 3.0) or "")
                if displays:
                    return item(displays, "xrandr")
            return _missing("display", "no display server reachable from the server process")

        return self._probe("displays", detect)

    @staticmethod
    def _windows_monitors() -> list[dict[str, Any]]:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        try:
            shcore = ctypes.windll.shcore  # type: ignore[attr-defined]
        except OSError:
            shcore = None

        class MonitorInfo(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                        ("dwFlags", wintypes.DWORD)]

        monitors: list[dict[str, Any]] = []

        def callback(hmon: Any, _hdc: Any, _rect: Any, _data: Any) -> int:
            info = MonitorInfo()
            info.cbSize = ctypes.sizeof(MonitorInfo)
            user32.GetMonitorInfoW(hmon, ctypes.byref(info))
            r = info.rcMonitor
            dpi = None
            if shcore is not None:
                x, y = wintypes.UINT(), wintypes.UINT()
                if shcore.GetDpiForMonitor(hmon, 0, ctypes.byref(x), ctypes.byref(y)) == 0:
                    dpi = int(x.value)
            monitors.append({"name": f"display {len(monitors) + 1}", "primary": bool(info.dwFlags & 1),
                             "width": r.right - r.left, "height": r.bottom - r.top, "left": r.left, "top": r.top,
                             "dpi": dpi, "scale": round(dpi / 96, 2) if dpi else None,
                             "source": "EnumDisplayMonitors"})
            return 1

        proc = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_double)
        user32.EnumDisplayMonitors(None, None, proc(callback), 0)
        return monitors

    def _audio(self) -> dict[str, Any]:
        report = self._client or {}
        if "audio_inputs" not in report:
            return _missing("browser", "reported by the dashboard after it opens (the browser owns the microphone)")
        return item({"inputs": report["audio_inputs"], "outputs": report["audio_outputs"],
                     "input_labels": report.get("input_labels") or [],
                     "output_labels": report.get("output_labels") or [],
                     "labels_visible": report.get("labels_visible", False),
                     "reported_at": report.get("reported_at")}, "browser")

    # ------------------------------------------------------------------ browser report
    def client_report(self, report: dict[str, Any]) -> None:
        clean: dict[str, Any] = {"reported_at": self._clock()}
        for key in ("audio_inputs", "audio_outputs"):
            value = report.get(key)
            if isinstance(value, int) and 0 <= value <= 64:
                clean[key] = value
        for key in ("input_labels", "output_labels"):
            labels = report.get(key)
            if isinstance(labels, list):
                clean[key] = [str(x)[:80] for x in labels[:16]]
        clean["labels_visible"] = bool(report.get("labels_visible"))
        screen = report.get("screen")
        if isinstance(screen, dict):
            try:
                clean["screen"] = {"width": int(screen["width"]), "height": int(screen["height"]),
                                   "scale": round(float(screen.get("dpr") or 1), 2), "source": "browser"}
            except (KeyError, TypeError, ValueError):
                pass
        if "audio_inputs" in clean and "audio_outputs" not in clean:
            clean["audio_outputs"] = 0
        self._client = clean

    # ------------------------------------------------------------------ dynamic sample
    def sample(self) -> dict[str, Any]:
        ps = self._psutil
        if ps is None:
            return {"at": self._clock(), "available": False}
        vm = ps.virtual_memory()
        proc = ps.Process()
        rss = proc.memory_info().rss
        children = 0
        try:
            for child in proc.children(recursive=True):
                try:
                    children += child.memory_info().rss
                except (ps.NoSuchProcess, ps.AccessDenied):
                    continue
        except (ps.NoSuchProcess, ps.AccessDenied):
            pass
        battery = ps.sensors_battery() if hasattr(ps, "sensors_battery") else None
        swap = ps.swap_memory()
        return {
            "at": self._clock(), "available": True,
            "cpu_percent": ps.cpu_percent(None),
            "ram_total_mb": vm.total // 2**20, "ram_available_mb": vm.available // 2**20,
            "ram_used_percent": round(vm.percent, 1), "swap_used_percent": round(swap.percent, 1),
            "jarvis_rss_mb": round(rss / 2**20, 1), "jarvis_children_rss_mb": round(children / 2**20, 1),
            "battery_percent": round(battery.percent) if battery else None,
            "charging": bool(battery.power_plugged) if battery else None,
        }


def ollama_probe(settings: Any) -> Callable[[], dict[str, Any]]:
    """Local Ollama: reachable, installed models and what is loaded now (and whether it runs on a GPU)."""
    def probe() -> dict[str, Any]:
        import json
        import urllib.parse
        import urllib.request

        url = str(getattr(settings, "ollama_url", "") or "")
        host = (urllib.parse.urlsplit(url).hostname or "").lower()
        if host not in ("127.0.0.1", "localhost", "::1"):
            return _missing("ollama", "only a local Ollama (127.0.0.1) is probed")
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(url.rstrip("/") + "/api/tags", timeout=1.5) as resp:  # noqa: S310 - loopback
                tags = json.loads(resp.read().decode("utf-8"))
            with opener.open(url.rstrip("/") + "/api/ps", timeout=1.5) as resp:  # noqa: S310 - loopback
                running = json.loads(resp.read().decode("utf-8"))
        except (OSError, ValueError):
            return item({"reachable": False}, "ollama", "not_detected")
        loaded = [{"name": m.get("name"), "size_mb": int(m.get("size", 0)) // 2**20,
                   "vram_mb": int(m.get("size_vram", 0)) // 2**20} for m in running.get("models", [])]
        return item({"reachable": True, "models": [m.get("name") for m in tags.get("models", [])][:30],
                     "loaded": loaded, "gpu_in_use": any(m["vram_mb"] > 0 for m in loaded)}, "ollama",
                    "tested" if loaded else "detected")

    return probe
