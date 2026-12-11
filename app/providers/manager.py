"""Selects the active provider. Never switches providers on its own (no automatic failover)."""

from __future__ import annotations

import logging
import threading
from typing import Any

from ..config import Settings
from ..settings_store import SettingsStore
from .base import Provider, ProviderError
from .http import Transport
from .policy import data_use_notice, is_billable, provider_problem

log = logging.getLogger("jarvis.providers")


class ProviderSelectionError(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class ProviderManager:
    def __init__(self, settings: Settings, store: SettingsStore, *, transport: Transport | None = None,
                 override: Provider | None = None) -> None:
        self.settings = settings
        self._store = store
        self._transport = transport
        self._override = override
        self._cache: dict[tuple[str, str | None], Provider] = {}
        self._lock = threading.Lock()
        self.startup_notice: str | None = None

        name, model = settings.provider, settings.default_model(settings.provider)
        stored = store.get("provider.selection")
        if override is None and isinstance(stored, dict):
            s_name, s_model = stored.get("provider"), stored.get("model")
            problem = provider_problem(settings, s_name, s_model) if isinstance(s_name, str) else "invalid"
            if problem is None:
                name, model = s_name, s_model
            else:
                # Fall back to the environment's provider, which already passed validation at startup.
                self.startup_notice = f"Stored provider selection ignored: {problem}"
                log.warning("%s", self.startup_notice)
        self._name = name
        self._model = model if name != "fake" else None

    # ------------------------------------------------------------------ construction
    def _build(self, name: str, model: str | None) -> Provider:
        if name == "fake":
            from .fake import FakeProvider

            return FakeProvider()
        if name == "ollama":
            from .ollama import OllamaProvider

            if not model:
                raise ProviderError("provider_not_configured")
            return OllamaProvider(self.settings.ollama_url, model, transport=self._transport,
                                  max_retries=self.settings.provider_max_retries,
                                  timeout_s=self.settings.ollama_timeout_s, temperature=self.settings.temperature,
                                  num_ctx=self.settings.ollama_num_ctx, keep_alive=self.settings.ollama_keep_alive,
                                  num_thread=self.settings.ollama_num_thread)
        key = self.settings.api_key(name)
        if not key or model is None:
            raise ProviderError("provider_not_configured")
        if name == "gemini":
            from .gemini import GeminiProvider

            return GeminiProvider(key, model, transport=self._transport,
                                  max_retries=self.settings.provider_max_retries,
                                  temperature=self.settings.temperature)
        if name == "openai":
            from .openai import OpenAIProvider

            return OpenAIProvider(key, model, transport=self._transport,
                                  max_retries=self.settings.provider_max_retries)
        raise ProviderError("provider_not_configured")

    def get(self, name: str, model: str | None = None) -> Provider:
        model = model if model is not None else self.settings.default_model(name)
        with self._lock:
            key = (name, model if name != "fake" else None)
            if key not in self._cache:
                self._cache[key] = self._build(name, model)
            return self._cache[key]

    # ------------------------------------------------------------------ active provider
    def active(self) -> Provider:
        if self._override is not None:
            return self._override
        return self.get(self._name, self._model)

    @property
    def active_name(self) -> str:
        return self._override.name if self._override is not None else self._name

    def active_billable(self) -> bool:
        if self._override is not None:
            return False
        return is_billable(self.settings, self._name)

    def select(self, name: str, model: str | None = None) -> None:
        if self._override is not None:
            raise ProviderSelectionError("provider is fixed by the test configuration")
        model = model or self.settings.default_model(name)
        problem = provider_problem(self.settings, name, model if name != "fake" else None)
        if problem is not None:
            raise ProviderSelectionError(problem)
        self.get(name, model)  # fail early if construction is impossible
        self._name, self._model = name, (model if name != "fake" else None)
        self._store.set("provider.selection", {"provider": name, "model": self._model})

    def gemini_client(self, model: str | None = None) -> Any | None:
        """A Gemini client for auxiliary features (speech-to-text, embeddings) if a key is configured."""
        if not self.settings.api_key("gemini"):
            return None
        return self.get("gemini", model)

    def status(self) -> dict[str, Any]:
        providers = []
        for name in ("fake", "gemini", "openai", "ollama"):
            problem = provider_problem(self.settings, name)
            providers.append({
                "name": name,
                "configured": name == "fake" or bool(self.settings.api_key(name))
                or (name == "ollama" and bool(self.settings.ollama_model)),
                "billable": is_billable(self.settings, name),
                "selectable": problem is None,
                "reason": problem,
                "models": self.settings.model_choices(name) if name != "fake" else [],
                "default_model": self.settings.default_model(name),
                "data_use": data_use_notice(self.settings, name),
            })
        active = self.active()
        return {
            "active": {
                "name": active.name,
                "kind": active.kind,
                "model": active.model,
                "external": active.external,
                "billable": self.active_billable(),
                "data_use": data_use_notice(self.settings, active.name),
            },
            "providers": providers,
            "paid_usage_allowed": self.settings.allow_paid_usage,
            "gemini_tier": self.settings.gemini_tier,
            "daily_cost_limit_usd": self.settings.daily_cost_limit_usd,
            "automatic_failover": False,
            "notice": self.startup_notice,
        }

    async def check(self, name: str) -> dict[str, Any]:
        if name == "fake":
            return {"reachable": True, "model_available": True, "offline": True}
        problem = provider_problem(self.settings, name)
        if problem is not None and "billable" not in problem:
            raise ProviderSelectionError(problem)
        provider = self.get(name)
        return await provider.check()  # type: ignore[attr-defined]
