"""Model provider adapters: deterministic fake (offline), Google Gemini, OpenAI."""

from __future__ import annotations

from ..config import Settings
from .base import Provider, ProviderError


def build_provider(settings: Settings) -> Provider:
    """Build the provider configured in the environment (kept for backwards compatibility)."""
    if settings.provider == "fake":
        from .fake import FakeProvider

        return FakeProvider()
    raise ProviderError("use ProviderManager for real providers")


def describe(provider: Provider) -> dict[str, object]:
    return {
        "name": provider.name,
        "kind": provider.kind,
        "model": provider.model,
        "external": provider.external,
    }


__all__ = ["Provider", "ProviderError", "build_provider", "describe"]
