"""0.5 requirement 9: browser first-run wizard (API level; the page itself is checked by scripts/ui_check.py)."""

from __future__ import annotations

from pathlib import Path

from tests.v3helpers import V3

KEY = "AIzaSyD-wizard-test-key-0123456789abcdef"


def env_with(tmp_path: Path, **kw):  # type: ignore[no-untyped-def]
    return V3(tmp_path, env_path=tmp_path / ".env", **kw)


def test_setup_page_is_served_with_the_session_and_strict_csp(tmp_path: Path) -> None:
    env = env_with(tmp_path)
    page = env.b.client.get("/setup")
    assert page.status_code == 200 and 'name="csrf-token"' in page.text and "{{CSRF_TOKEN}}" not in page.text
    assert "script-src 'self'" in page.headers["content-security-policy"]
    assert "<script>" not in page.text and "style=" not in page.text  # no inline code
    status = env.b.get("/api/setup/status").json()
    assert status["done"] is False and status["profile"] == "light"


def test_offline_choice_and_finish(tmp_path: Path) -> None:
    env = env_with(tmp_path)
    saved = env.post("/api/setup/provider", {"provider": "fake"}).json()
    assert saved["provider"] == "fake"
    assert "JARVIS_PROVIDER=fake" in (tmp_path / ".env").read_text("utf-8")
    assert env.post("/api/setup/finish").json() == {"done": True}
    assert env.b.get("/api/setup/status").json()["done"] is True


def test_gemini_key_is_saved_privately_and_never_returned(tmp_path: Path) -> None:
    from app.providers.http import HttpResponse

    calls: list[str] = []

    async def transport(method, url, headers, data, timeout):  # type: ignore[no-untyped-def]
        calls.append(url)
        return HttpResponse(200, {"models": [{"name": "models/gemini-3.5-flash"}]}, {})

    env = env_with(tmp_path, transport=transport)
    response = env.post("/api/setup/provider", {"provider": "gemini", "api_key": KEY})
    assert response.status_code == 200, response.text
    assert KEY not in response.text
    assert f"JARVIS_GEMINI_API_KEY={KEY}" in (tmp_path / ".env").read_text("utf-8")
    assert env.b.get("/api/providers").json()["active"]["name"] == "gemini"
    status = env.b.get("/api/setup/status")
    assert status.json()["gemini_key"] is True and KEY not in status.text
    with env.hub.db.read() as conn:
        rows = " ".join(str(tuple(r)) for r in conn.execute("SELECT * FROM audit_events"))
    assert KEY not in rows
    assert env.post("/api/setup/provider", {"provider": "gemini", "api_key": "short"}).status_code == 422


def test_ollama_needs_a_model_and_reports_when_not_running(tmp_path: Path) -> None:
    env = env_with(tmp_path, ollama_url="http://127.0.0.1:9")  # nothing listens there
    info = env.b.get("/api/setup/ollama").json()
    assert info["reachable"] is False and "ollama pull" in info["note"] and info["recommended"][0] == "qwen2.5:3b"
    assert env.post("/api/setup/provider", {"provider": "ollama"}).status_code == 422


def test_desktop_check_reports_honestly(tmp_path: Path) -> None:
    env = env_with(tmp_path)  # mock desktop in tests
    result = env.post("/api/setup/desktop-check", {"launch_test": True}).json()
    assert result["available"] is True and result["backend"] == "mock"
    assert result["launch_test"]["ok"] is True
    off = env_with(tmp_path / "off", feature_desktop=False)
    assert off.post("/api/setup/desktop-check", {"launch_test": True}).json()["available"] is False


def test_suggested_folders_exist_and_paths_are_not_exposed_in_the_folder_list(tmp_path: Path) -> None:
    env = env_with(tmp_path)
    env.folder("uni")
    status = env.b.get("/api/setup/status").json()
    assert [f["label"] for f in status["folders"]] == ["uni"] and status["folders"][0]["path"] is None
    for item in status["suggested_folders"]:
        assert Path(item["path"]).is_dir()
