"""Shared helpers for the 0.3 tests: an app whose data lives apart from the user's folders."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from app.config import Settings
from app.desktop.mock import MockDesktop
from app.main import create_app
from app.providers.base import ProviderRequest, ProviderResponse, ToolCall
from .conftest import Browser, FakeClock

V3_DEFAULTS: dict[str, Any] = {"desktop_backend": "mock", "search_provider": "none", "desktop_overlay": False}


class Script:
    """Scripted 'real' provider: returns responses in order and records requests (like tests/test_orchestrator)."""

    name = "stub"
    kind = "real"
    model = "stub-model"

    def __init__(self, *responses: ProviderResponse, external: bool = False) -> None:
        self.responses = list(responses)
        self.requests: list[ProviderRequest] = []
        self.external = external

    async def complete(self, request: ProviderRequest) -> ProviderResponse:
        self.requests.append(request)
        return self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]


def call(name: str, **arguments: Any) -> ProviderResponse:
    return ProviderResponse(tool_calls=(ToolCall(id=f"c_{name}", name=name, arguments=dict(arguments)),))


def calls(*items: tuple[str, dict[str, Any]]) -> ProviderResponse:
    return ProviderResponse(tool_calls=tuple(ToolCall(id=f"c{i}_{n}", name=n, arguments=a) for i, (n, a) in enumerate(items)))


def text(value: str) -> ProviderResponse:
    return ProviderResponse(text=value)


class V3:
    def __init__(self, tmp_path: Path, provider: Any = None, *, desktop: Any = None, capture: Any = None,
                 search_transport: Any = None, browser_factory: Any = None, transport: Any = None,
                 **overrides: Any) -> None:
        self.home = tmp_path / "home"
        self.home.mkdir(parents=True, exist_ok=True)
        options = {**V3_DEFAULTS, **overrides}
        self.settings = Settings(_env_file=None, db_path=tmp_path / "data" / "jarvis.db", **options)
        self.desktop = desktop if desktop is not None else (MockDesktop() if options["desktop_backend"] == "mock" else None)
        self.clock = FakeClock()
        self.app = create_app(self.settings, provider=provider, clock=self.clock, desktop_backend=self.desktop,
                              capture_backend=capture, search_transport=search_transport,
                              browser_factory=browser_factory, transport=transport)
        self.b = Browser(self.app)
        self.hub = self.app.state.services.hub

    def folder(self, name: str, *, access: str = "readwrite", external_ai: bool = False,
               trusted_code: bool = False) -> Path:
        path = self.home / name
        path.mkdir(parents=True, exist_ok=True)
        response = self.b.client.post("/api/folders", json={"path": str(path), "label": name, "access": access,
                                                            "external_ai": external_ai, "trusted_code": trusted_code},
                                       headers=self.b.headers())
        assert response.status_code == 200, response.text
        return path

    def post(self, path: str, body: Any = None) -> Any:
        return self.b.client.post(path, json=body, headers=self.b.headers())

    def patch(self, path: str, body: Any) -> Any:
        return self.b.client.patch(path, json=body, headers=self.b.headers())

    def scope(self, scope: str, mode: str) -> None:
        response = self.patch("/api/permissions", {"scope": scope, "mode": mode})
        assert response.status_code == 200, response.text

    def run(self, run_id: str) -> dict[str, Any]:
        response = self.b.get(f"/api/runs/{run_id}")
        assert response.status_code == 200, response.text
        return response.json()
