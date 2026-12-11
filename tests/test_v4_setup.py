"""0.4 first-run setup wizard and diagnostics (Python parts of the Windows setup experience)."""

from __future__ import annotations

from pathlib import Path

from app.diagnose import collect, render
from app.setup import WizardIO, env_value, read_env, run_wizard, set_env

KEY = "AIzaSyD-test-key-1234567890abcdefghij"


def scripted(*answers: str, secrets: tuple[str, ...] = ()) -> WizardIO:
    queue, hidden, said = list(answers), list(secrets), []
    io = WizardIO(ask=lambda prompt: queue.pop(0) if queue else "",
                  secret=lambda prompt: hidden.pop(0) if hidden else "", say=said.append)
    io.lines = said
    return io


def test_wizard_writes_gemini_settings_without_echoing_the_key(tmp_path: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    # the optional "multilingual search" question appears only when fastembed is installed: keep the script fixed
    from app.files.embeddings import FastEmbedEmbedder

    monkeypatch.setattr(FastEmbedEmbedder, "installed", staticmethod(lambda: False))
    env = tmp_path / ".env"
    env.write_text("# my notes\nJARVIS_TIMEZONE=Europe/Berlin\n", encoding="utf-8")
    study = tmp_path / "Studium"
    study.mkdir()
    io = scripted("2", "student@example.org", str(study), "yes", "no", secrets=(KEY,))
    summary = run_wizard(io, env, lang="de", db_path=tmp_path / "data" / "jarvis.db")
    lines = read_env(env)
    assert env_value(lines, "JARVIS_GEMINI_API_KEY") == KEY and env_value(lines, "JARVIS_PROVIDER") == "gemini"
    assert env_value(lines, "JARVIS_TIMEZONE") == "Europe/Berlin" and "# my notes" in lines  # kept
    assert env_value(lines, "JARVIS_WEB_CONTACT") == "student@example.org"
    assert (tmp_path / ".env.bak").exists()
    assert summary["folder"]["authorized"] is True and summary["folder"]["watch"] is True
    assert KEY not in "\n".join(io.lines) and KEY not in str(summary)
    assert any("Schlüssel in .env gespeichert" in line for line in io.lines)


def test_invalid_key_is_not_saved_and_falls_back_to_offline(tmp_path: Path) -> None:
    env = tmp_path / ".env"
    summary = run_wizard(scripted("2", "", "", secrets=("short key",)), env, lang="en",
                         db_path=tmp_path / "data" / "j.db")
    assert summary["provider"] == "fake" and env_value(read_env(env), "JARVIS_GEMINI_API_KEY") is None


def test_openai_needs_explicit_paid_consent_and_a_daily_limit(tmp_path: Path) -> None:
    env = tmp_path / ".env"
    refused = run_wizard(scripted("4", "no", ""), env, lang="en", db_path=tmp_path / "data" / "j.db")
    assert refused["provider"] == "fake" and env_value(read_env(env), "JARVIS_ALLOW_PAID_USAGE") is None
    run_wizard(scripted("4", "yes", "500", "", "", "no", secrets=("sk-proj-abcdefghijklmnopqrstuvwxyz",)), env,
               lang="en", db_path=tmp_path / "data" / "j.db")
    lines = read_env(env)
    assert env_value(lines, "JARVIS_ALLOW_PAID_USAGE") == "true"
    assert env_value(lines, "JARVIS_DAILY_COST_LIMIT_USD") == "50"  # capped


def test_unsafe_folders_are_refused_by_the_wizard(tmp_path: Path) -> None:
    summary = run_wizard(scripted("1", "", "/", "no"), tmp_path / ".env", lang="ar",
                         db_path=tmp_path / "data" / "j.db")
    assert summary["folder"]["authorized"] is False


def test_env_editing_rejects_newlines_and_replaces_in_place() -> None:
    lines = set_env(["A=1", "B=2", "A=3"], "A", "x")
    assert lines == ["A=x", "B=2"]
    try:
        set_env([], "A", "x\nJARVIS_HOST=0.0.0.0")
    except ValueError:
        pass
    else:
        raise AssertionError("newline accepted")


def test_diagnostics_never_contain_keys(tmp_path: Path) -> None:
    from app.config import Settings

    settings = Settings(_env_file=None, db_path=tmp_path / "data" / "jarvis.db", gemini_api_key=KEY)
    report = collect(settings)
    text = render(report, (KEY,))
    assert KEY not in text and '"gemini_api_key": "set"' in text
    assert report["database"]["exists"] is False and "fastapi" in report["packages"]
