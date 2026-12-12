"""Operating modes (0.6.0, spec sections 4-5): Eco, Light, Hybrid, Power, Private, Auto - plus custom profiles.

A mode is a resource policy (background work, concurrency, worker memory, model loading/unloading, sampling,
voice/screen behaviour, thresholds) and a privacy policy (what may leave the computer). Rules:
- A mode never changes permissions, scopes, approvals or autonomy (they live in other stores; nothing here writes
  them) - tested.
- Auto picks only among Eco/Light/Hybrid/Power and keeps the owner's privacy policy: it never enables cloud transfer
  to gain performance, never leaves Private and never selects it on its own.
- Switching to Private blocks cloud calls immediately, also for a task that is running (it fails closed rather than
  switching to another provider). Leaving Private is always a manual action.
- Settings the owner set explicitly (environment / .env) win over mode values, as in 0.5.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from dataclasses import asdict, dataclass, field, fields, replace
from typing import Any

from .privacy import KINDS, PRIVATE, PrivacyPolicy

log = logging.getLogger("jarvis.modes")

BUILTIN = ("eco", "light", "hybrid", "power", "private")
MODES = (*BUILTIN, "auto")
LEGACY = {"standard": "hybrid"}  # 0.5 profile name


@dataclass(frozen=True)
class ResourcePolicy:
    sampling_interval_s: float = 30.0          # resource sampling (0 = only on request)
    max_concurrent_runs: int = 1               # tasks running at the same time; more wait (backpressure)
    watch_interval_s: float = 900.0            # background re-indexing of watched folders (0 = off)
    watch_pass_budget_s: float = 15.0
    index_time_budget_s: float = 60.0
    background_indexing: str = "pause_on_pressure"  # on | pause_on_pressure | off
    embedding_threads: int = 2
    isolated_memory_mb: int = 768              # parsing worker budget on top of the bare interpreter
    isolated_idle_s: float = 60.0
    web_max_sources: int = 4
    model_idle_unload_s: float = 120.0         # unload local speech/embedding models after this idle time
    ollama_num_ctx: int = 4096
    ollama_keep_alive: str = "2m"
    gpu: str = "off"                           # off | auto (use a GPU only where one was detected and tested)
    vram_budget_mb: int = 0                    # advisory; Ollama is told only "GPU or not" (num_gpu=0)
    hands_free_voice: bool = True              # hands-free conversations allowed (push-to-talk always is)
    wake_word: bool = False                    # local wake-word listening allowed
    screen_monitoring: str = "on_demand"       # on_demand | off (continuous monitoring is never a default)
    local_models: str = "optional"             # none | optional | preferred | required
    ram_pressure_percent: float = 85.0         # thresholds for the resource manager
    cpu_pressure_percent: float = 90.0
    battery_low_percent: float = 20.0


RESOURCE_KEYS = {f.name for f in fields(ResourcePolicy)}
SETTINGS_KEYS = ("watch_interval_s", "watch_pass_budget_s", "index_time_budget_s", "embedding_threads",
                 "isolated_memory_mb", "isolated_idle_s", "web_max_sources", "ollama_num_ctx", "ollama_keep_alive")
LIMITS: dict[str, tuple[float, float]] = {
    "sampling_interval_s": (0, 3600), "max_concurrent_runs": (1, 8), "watch_interval_s": (0, 86_400),
    "watch_pass_budget_s": (1, 600), "index_time_budget_s": (5, 3600), "embedding_threads": (1, 64),
    "isolated_memory_mb": (128, 32_768), "isolated_idle_s": (5, 86_400), "web_max_sources": (1, 10),
    "model_idle_unload_s": (0, 86_400), "ollama_num_ctx": (512, 131_072), "vram_budget_mb": (0, 262_144),
    "ram_pressure_percent": (50, 99), "cpu_pressure_percent": (50, 100), "battery_low_percent": (0, 90),
}
CHOICES: dict[str, tuple[str, ...]] = {
    "background_indexing": ("on", "pause_on_pressure", "off"), "gpu": ("off", "auto"),
    "screen_monitoring": ("on_demand", "off"), "local_models": ("none", "optional", "preferred", "required"),
}


@dataclass(frozen=True)
class Mode:
    name: str
    label: str
    purpose: str
    resources: ResourcePolicy
    privacy: PrivacyPolicy = field(default_factory=PrivacyPolicy)
    base: str | None = None        # custom profiles: the built-in mode they start from
    custom: bool = False
    impact: dict[str, str] = field(default_factory=dict)

    def public(self) -> dict[str, Any]:
        return {"name": self.name, "label": self.label, "purpose": self.purpose, "base": self.base,
                "custom": self.custom, "resources": asdict(self.resources), "privacy": self.privacy.public(),
                "impact": self.impact}


R = ResourcePolicy
BUILTIN_MODES: dict[str, Mode] = {
    "eco": Mode("eco", "Eco", "battery and low-resource devices: cloud AI, minimal background work",
                R(sampling_interval_s=60, max_concurrent_runs=1, watch_interval_s=0, watch_pass_budget_s=10,
                  index_time_budget_s=30, background_indexing="off", embedding_threads=1, isolated_memory_mb=512,
                  isolated_idle_s=30, web_max_sources=3, model_idle_unload_s=30, ollama_num_ctx=2048,
                  ollama_keep_alive="0", hands_free_voice=False, wake_word=False, local_models="none",
                  ram_pressure_percent=80, cpu_pressure_percent=80, battery_low_percent=30),
                impact={"background": "none (folders are indexed only when you ask)", "idle_ram": "lowest",
                        "voice": "push-to-talk only", "models": "unloaded immediately"}),
    "light": Mode("light", "Light", "everyday laptops (8-16 GB RAM, no GPU): cloud AI, everything else on demand",
                  R(),
                  impact={"background": "watched folders every 15 min, paused under pressure",
                          "idle_ram": "about 60 MB backend (measured in the build environment)",
                          "voice": "push-to-talk and hands-free", "models": "no local language model by default"}),
    "hybrid": Mode("hybrid", "Hybrid", "local embeddings, indexing and speech; cloud reasoning for complex tasks",
                   R(sampling_interval_s=20, max_concurrent_runs=2, watch_interval_s=300, watch_pass_budget_s=30,
                     index_time_budget_s=120, embedding_threads=4, isolated_memory_mb=1536, isolated_idle_s=600,
                     web_max_sources=5, model_idle_unload_s=600, ollama_num_ctx=8192, ollama_keep_alive="10m",
                     gpu="auto", wake_word=True, local_models="preferred"),
                   impact={"background": "watched folders every 5 min", "idle_ram": "higher once local models load "
                           "(embedding model ~0.2 GB, Whisper small ~0.5 GB)", "voice": "local speech recognition if "
                           "installed", "models": "kept 10 min after use"}),
    "power": Mode("power", "Power", "desktop PCs with a dedicated GPU and plenty of RAM",
                  R(sampling_interval_s=15, max_concurrent_runs=3, watch_interval_s=300, watch_pass_budget_s=60,
                    index_time_budget_s=240, background_indexing="on", embedding_threads=8, isolated_memory_mb=4096,
                    isolated_idle_s=900, web_max_sources=6, model_idle_unload_s=1800, ollama_num_ctx=16384,
                    ollama_keep_alive="30m", gpu="auto", vram_budget_mb=0, wake_word=True, local_models="preferred",
                    ram_pressure_percent=90, cpu_pressure_percent=95),
                  impact={"background": "watched folders every 5 min, not paused", "idle_ram": "highest (larger "
                          "local models stay loaded 30 min)", "voice": "local, GPU if tested", "models":
                          "GPU only where detected AND tested"}),
    "private": Mode("private", "Private / offline", "sensitive information: nothing leaves this computer",
                    R(sampling_interval_s=30, max_concurrent_runs=1, watch_interval_s=900, embedding_threads=2,
                      isolated_memory_mb=1024, model_idle_unload_s=300, ollama_keep_alive="5m", gpu="auto",
                      local_models="required"),
                    privacy=PRIVATE,
                    impact={"background": "as Light", "idle_ram": "as Light until a local model loads",
                            "voice": "local or on-device only", "models": "local only - needs Ollama for chat",
                            "cloud": "blocked"}),
}

AUTO_DWELL_S = 300.0  # auto mode keeps a choice at least this long (no flapping)


class ModeError(Exception):
    def __init__(self, code: str, detail: str | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.detail = detail


def validate_overrides(base: Mode, overrides: dict[str, Any]) -> tuple[ResourcePolicy, PrivacyPolicy]:
    resources = base.resources
    privacy = base.privacy
    for key, value in overrides.items():
        if key in RESOURCE_KEYS:
            current = getattr(resources, key)
            if key in CHOICES:
                if value not in CHOICES[key]:
                    raise ModeError("invalid_profile", f"{key} must be one of {', '.join(CHOICES[key])}")
            elif isinstance(current, bool):
                if not isinstance(value, bool):
                    raise ModeError("invalid_profile", f"{key} must be true or false")
            elif key == "ollama_keep_alive":
                if not isinstance(value, str) or not re.fullmatch(r"-?\d+[smh]?", value):
                    raise ModeError("invalid_profile", "ollama_keep_alive like 0, 5m, 1h")
            else:
                low, high = LIMITS[key]
                if not isinstance(value, (int, float)) or isinstance(value, bool) or not low <= value <= high:
                    raise ModeError("invalid_profile", f"{key} must be between {low:g} and {high:g}")
                value = int(value) if isinstance(current, int) else float(value)
            resources = replace(resources, **{key: value})
        elif key in KINDS:
            if not isinstance(value, bool):
                raise ModeError("invalid_profile", f"{key} must be true or false")
            if value and getattr(base.privacy, key) is False:
                # a profile built on Private can never let data out
                raise ModeError("privacy_cannot_be_relaxed", f"{key} is blocked in the base mode {base.name}")
            privacy = replace(privacy, **{key: value})
        else:
            raise ModeError("invalid_profile", f"unknown setting {key}")
    return resources, privacy


class ModeManager:
    def __init__(self, settings: Any, store: Any, hub: Any, *, audit: Any = None, providers: Any = None,
                 voice: Any = None, clock: Any = time.time) -> None:
        self.settings = settings
        self._store = store
        self.hub = hub
        self._audit = audit
        self._providers = providers
        self._voice = voice
        self._clock = clock
        self._lock = threading.RLock()
        self.explicit: frozenset[str] = frozenset(getattr(settings, "mode_explicit_keys", ()) or ())
        self._auto_choice: str | None = None
        self._auto_since = 0.0
        self._auto_reasons: list[str] = []
        self.history: list[dict[str, Any]] = []
        saved = store.get("modes", {}) or {}
        self._custom: dict[str, dict[str, Any]] = dict(saved.get("custom") or {})
        wanted = saved.get("current") or LEGACY.get(str(settings.profile), str(settings.profile))
        self._current = wanted if wanted in self.names() else "light"

    # ------------------------------------------------------------------ catalogue
    def names(self) -> list[str]:
        return [*MODES, *self._custom.keys()]

    def mode(self, name: str) -> Mode:
        if name in BUILTIN_MODES:
            return BUILTIN_MODES[name]
        if name in self._custom:
            spec = self._custom[name]
            base = BUILTIN_MODES[spec["base"]]
            resources, privacy = validate_overrides(base, spec.get("overrides") or {})
            return Mode(name, spec.get("label") or name, f"custom profile based on {base.label}", resources,
                        privacy, base=base.name, custom=True, impact=base.impact)
        raise ModeError("unknown_mode", name)

    @property
    def current(self) -> str:
        return self._current

    def effective(self) -> Mode:
        """The policy in force: for Auto, the mode it chose (with the base privacy policy)."""
        if self._current == "auto":
            chosen = self.mode(self._auto_choice or "light")
            return replace(chosen, name="auto", label=f"Auto ({chosen.label})", privacy=self._base_privacy())
        return self.mode(self._current)

    def _base_privacy(self) -> PrivacyPolicy:
        """The owner's own privacy settings outside Private mode (auto never relaxes them)."""
        stored = (self._store.get("modes", {}) or {}).get("base_privacy") or {}
        return PrivacyPolicy(**{k: bool(stored.get(k, True)) for k in KINDS})

    # ------------------------------------------------------------------ switching
    def select(self, name: str, *, by: str = "owner") -> dict[str, Any]:
        name = LEGACY.get(name, name)
        if name not in self.names():
            raise ModeError("unknown_mode", name)
        with self._lock:
            previous = self._current
            if by != "owner" and (previous == "private" or name == "private"):
                # automatic changes never leave or enter Private
                raise ModeError("private_mode_is_manual")
            self._current = name
            if name == "auto":
                self._auto_choice = None
                self.evaluate_auto(force=True)
            self._save()
            applied = self.apply()
        self._log_change(previous, name, by)
        return applied

    def _log_change(self, previous: str, new: str, by: str) -> None:
        entry = {"at": self._clock(), "from": previous, "to": new, "by": by}
        self.history = [*self.history[-49:], entry]
        if self._audit is not None:
            self._audit.record(event_type="mode_changed", status="ok", tool=f"{previous}->{new}", agent=by)

    def _save(self) -> None:
        saved = dict(self._store.get("modes", {}) or {})
        saved.update(current=self._current, custom=self._custom)
        self._store.set("modes", saved)

    # ------------------------------------------------------------------ custom profiles
    def save_profile(self, name: str, label: str | None, base: str, overrides: dict[str, Any]) -> dict[str, Any]:
        if not re.fullmatch(r"[a-z][a-z0-9_-]{1,31}", name or "") or name in MODES or name in LEGACY:
            raise ModeError("invalid_profile_name", "lowercase letters, digits, - and _ (not a built-in name)")
        if base not in BUILTIN_MODES:
            raise ModeError("invalid_profile", f"base must be one of {', '.join(BUILTIN)}")
        validate_overrides(BUILTIN_MODES[base], overrides)
        with self._lock:
            if len(self._custom) >= 20 and name not in self._custom:
                raise ModeError("too_many_profiles")
            self._custom[name] = {"label": (label or name)[:40], "base": base, "overrides": dict(overrides)}
            self._save()
            if self._current == name:
                self.apply()
        return self.mode(name).public()

    def delete_profile(self, name: str) -> None:
        with self._lock:
            if name not in self._custom:
                raise ModeError("unknown_mode", name)
            del self._custom[name]
            if self._current == name:
                self._current = "light"
                self.apply()
            self._save()

    # ------------------------------------------------------------------ auto
    def recommend(self, profile: dict[str, Any] | None = None, sample: dict[str, Any] | None = None
                  ) -> tuple[str, list[str]]:
        """Pick Eco/Light/Hybrid/Power from what the hardware has and is doing. Deterministic and explainable."""
        hardware = getattr(self.hub, "hardware", None)
        profile = profile or (hardware.profile() if hardware is not None else {})
        sample = sample or (hardware.sample() if hardware is not None else {})
        val = lambda section: (profile.get(section) or {}).get("value") or {}  # noqa: E731
        ram_total = (val("memory").get("total_mb") or sample.get("ram_total_mb") or 0) / 1024
        cores = val("cpu").get("logical_cores") or 0
        power = val("power")
        on_battery = bool(power.get("has_battery")) and sample.get("charging") is False
        battery = sample.get("battery_percent")
        ollama = val("backends").get("ollama") or {}
        gpu_ok = bool(val("cuda").get("usable")) or bool((ollama.get("value") or {}).get("gpu_in_use"))
        reasons: list[str] = []
        if power.get("battery_saver"):
            return "eco", ["Windows battery saver is on"]
        if on_battery and battery is not None and battery <= 30:
            return "eco", [f"on battery at {battery}%"]
        if ram_total and ram_total < 7.5:
            return "eco", [f"{ram_total:.0f} GB RAM"]
        if (sample.get("ram_available_mb") or 10**9) < 1200:
            return "eco", [f"only {sample['ram_available_mb']} MB RAM free"]
        if gpu_ok and ram_total >= 15 and not on_battery:
            choice = "power"
            reasons.append("a GPU was detected and tested")
        elif ram_total >= 15 and cores >= 8 and not on_battery:
            choice = "hybrid"
            reasons.append(f"{ram_total:.0f} GB RAM, {cores} logical cores, on mains power")
        else:
            choice = "light"
            reasons.append(f"{ram_total:.0f} GB RAM, {cores} logical cores"
                           + (", on battery" if on_battery else "") + ", no tested GPU" * (not gpu_ok))
        cpu = sample.get("cpu_percent")
        if cpu is not None and cpu >= 85 and choice != "eco":
            choice = {"power": "hybrid", "hybrid": "light", "light": "eco"}[choice]
            reasons.append(f"CPU busy ({cpu:.0f}%) - one step lighter")
        return choice, reasons

    def evaluate_auto(self, *, force: bool = False, sample: dict[str, Any] | None = None) -> str | None:
        """In Auto mode: (re)choose the effective mode, at most every AUTO_DWELL_S unless forced."""
        if self._current != "auto":
            return None
        now = self._clock()
        if not force and self._auto_choice is not None and now - self._auto_since < AUTO_DWELL_S:
            return self._auto_choice
        choice, reasons = self.recommend(sample=sample)
        if choice != self._auto_choice:
            previous = self._auto_choice
            self._auto_choice, self._auto_since, self._auto_reasons = choice, now, reasons
            if previous is not None:
                self._log_change(f"auto:{previous}", f"auto:{choice}", "auto")
                self.apply()
        else:
            self._auto_reasons = reasons
        return choice

    # ------------------------------------------------------------------ applying a policy
    def apply(self) -> dict[str, Any]:
        """Push the effective policy into the running components. Never touches permissions or approvals."""
        mode = self.effective()
        res = mode.resources
        changed = []
        for key in SETTINGS_KEYS:
            if key in self.explicit:
                continue  # the owner set it explicitly: that wins
            value = getattr(res, key)
            if getattr(self.settings, key, None) != value:
                object.__setattr__(self.settings, key, value)
                changed.append(key)
        guard = getattr(self.hub, "privacy", None)
        if guard is not None:
            guard.set_policy(mode.privacy)
        watcher = (getattr(self.hub, "extras", {}) or {}).get("watcher")
        if watcher is not None and hasattr(watcher, "reconfigure"):
            watcher.reconfigure(self.settings.watch_interval_s, self.settings.watch_pass_budget_s)
        resources = getattr(self.hub, "resources", None)
        if resources is not None:
            resources.configure(res)
        if self._providers is not None and any(k.startswith("ollama") for k in changed):
            self._providers.forget("ollama")  # rebuilt with the new context size / keep-alive on next use
        dense = getattr(getattr(self.hub, "index", None), "dense", None)
        if dense is not None:
            dense.local_files_only = mode.privacy.private  # private mode: models load from local files only
        if self._voice is not None and hasattr(self._voice, "configure"):
            self._voice.configure(model_idle_unload_s=res.model_idle_unload_s, private=mode.privacy.private,
                                  hands_free=res.hands_free_voice, wake_word=res.wake_word)
        watch = getattr(getattr(self.hub, "vision", None), "watch", None)
        if watch is not None:
            watch.allowed = lambda: self.effective().resources.screen_monitoring != "off"
            if res.screen_monitoring == "off" and watch.state.get("watching"):
                watch.stop("mode_disallows")
        # 0.7.0: MCP servers / plugins (stopped on entering Private mode), workflow engine, ...
        for listener in list((getattr(self.hub, "extras", {}) or {}).get("mode_listeners", [])):
            try:
                listener(mode)
            except Exception:  # noqa: BLE001 - one component never blocks applying a mode
                pass
        return self.state()

    # ------------------------------------------------------------------ reporting
    def state(self) -> dict[str, Any]:
        mode = self.effective()
        return {
            "current": self._current, "effective": mode.public(),
            "auto": {"choice": self._auto_choice, "reasons": self._auto_reasons,
                     "candidates": ["eco", "light", "hybrid", "power"]} if self._current == "auto" else None,
            "explicit_settings": sorted(self.explicit & set(SETTINGS_KEYS)),
            "modes": [self.mode(n).public() for n in BUILTIN] + [{"name": "auto", "label": "Auto", "purpose":
                      "chooses Eco/Light/Hybrid/Power from hardware, load, battery and network; never changes "
                      "privacy or permissions"}] + [self.mode(n).public() for n in self._custom],
            "history": self.history[-10:],
        }

    def comparison(self) -> list[dict[str, Any]]:
        rows = []
        for name in BUILTIN:
            m = BUILTIN_MODES[name]
            r = m.resources
            rows.append({"mode": name, "label": m.label, "cloud_ai": m.privacy.cloud_ai, "web": m.privacy.web,
                         "background_indexing": "off" if r.watch_interval_s == 0 else
                         f"every {int(r.watch_interval_s // 60)} min ({r.background_indexing})",
                         "parallel_tasks": r.max_concurrent_runs, "worker_memory_mb": r.isolated_memory_mb,
                         "local_models": r.local_models, "gpu": r.gpu, "hands_free_voice": r.hands_free_voice,
                         "wake_word": r.wake_word, "model_unload": f"after {int(r.model_idle_unload_s)} s idle",
                         "sampling_s": r.sampling_interval_s, **m.impact})
        return rows
