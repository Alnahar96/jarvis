"""Model provider adapters. Release 0.1 ships only the deterministic fake provider."""

from __future__ import annotations

from ..config import Settings
from .base import Provider, ProviderError


def build_provider(settings: Settings) -> Provider:
    if settings.provider == "fake":
        from .fake import FakeProvider

        return FakeProvider()
    # Settings validation already rejects anything else; keep a defensive error.
    raise ProviderError("provider_not_configured")


def describe(provider: Provider) -> dict[str, object]:
    return {
        "name": provider.name,
        "kind": provider.kind,
        "model": provider.model,
        "external": provider.external,
    }


__all__ = ["Provider", "ProviderError", "build_provider", "describe"]
