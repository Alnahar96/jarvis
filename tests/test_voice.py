"""Phase 2: voice backend. Speech engines are MOCKED here (no microphone, no model download, no network).

Verified: upload validation, engine selection/consent, disclosure data, audit, budgets, chat integration
with voice input and language override. NOT verified here: real recognition quality (needs the owner's
microphone/browser or a downloaded Whisper model) - see docs/VOICE.md.
"""

from __future__ import annotations

import io
import math
import struct
import wave
from pathlib import Path
from types import SimpleNamespace
from typing import Any


from app.main import create_app

from .conftest import Browser, FakeClock, make_settings
from .mocks import GEMINI_KEY, MockTransport, gemini_text


def make_wav(seconds: float = 1.0, rate: int = 16000) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        frames = b"".join(struct.pack("<h", int(3000 * math.sin(2 * math.pi * 440 * i / rate)))
                          for i in range(int(seconds * rate)))
        wav.writeframes(frames)
    return buffer.getvalue()


class FakeWhisperModel:
    instances: list[FakeWhisperModel] = []

    def __init__(self, size: str, device: str = "cpu", compute_type: str = "int8") -> None:
        self.size, self.device, self.compute_type = size, device, compute_type
        self.calls: list[dict[str, Any]] = []
        FakeWhisperModel.instances.append(self)

    def transcribe(self, audio: Any, language: str | None = None, beam_size: int = 5, vad_filter: bool = False):
        self.calls.append({"language": language, "beam_size": beam_size, "vad_filter": vad_filter,
                           "bytes": len(audio.read())})
        segments = [SimpleNamespace(text=" كم الساعة"), SimpleNamespace(text=" الآن؟ ")]
        return iter(segments), SimpleNamespace(language=language or "ar", language_probability=0.97)


def voice_browser(tmp_path: Path, **settings: Any) -> Browser:
    transport = settings.pop("transport", None)
    FakeWhisperModel.instances.clear()
    cfg = make_settings(tmp_path, **settings)
    return Browser(create_app(cfg, clock=FakeClock(), transport=transport, whisper_factory=FakeWhisperModel))


def upload(b: Browser, data: bytes, *, engine: str | None = None, language: str = "auto",
           content_type: str = "audio/wav"):
    query = f"?language={language}" + (f"&engine={engine}" if engine else "")
    return b.client.post(f"/api/voice/transcribe{query}", content=data,
                         headers={**b.headers(), "Content-Type": content_type})


# ------------------------------------------------------------------ config & disclosure
def test_voice_config_defaults_are_private(browser: Browser) -> None:
    config = browser.get("/api/voice/config").json()
    assert config["preferences"]["stt_engine"] == "browser"
    assert config["raw_audio_stored"] is False and config["continuous_listening"] is False
    engines = {e["name"]: e for e in config["engines"]}
    assert "Google" in engines["browser"]["disclosure"]  # browser STT may send audio to the vendor
    assert engines["gemini"]["available"] is False and "not authorized" in engines["gemini"]["reason"]
    assert engines["local_whisper"]["external"] is False


def test_local_whisper_reports_missing_package(browser: Browser, monkeypatch) -> None:
    from app.voice.stt import LocalWhisperSTT, STTUnavailable

    def missing_factory(self: LocalWhisperSTT) -> Any:
        raise STTUnavailable('faster-whisper is not installed (pip install -e ".[voice]")')

    monkeypatch.setattr(LocalWhisperSTT, "_load_factory", missing_factory)
    engines = {e["name"]: e for e in browser.get("/api/voice/config").json()["engines"]}
    assert engines["local_whisper"]["available"] is False and "pip install" in engines["local_whisper"]["reason"]
    response = upload(browser, make_wav(), engine="local_whisper")
    assert response.status_code == 503 and response.json()["error"]["code"] == "voice_engine_unavailable"


def test_selecting_external_engine_requires_opt_in(tmp_path: Path) -> None:
    b = voice_browser(tmp_path, gemini_api_key=GEMINI_KEY)
    response = b.client.patch("/api/voice/settings", json={"stt_engine": "gemini"}, headers=b.headers())
    assert response.status_code == 409 and "not authorized" in response.json()["error"]["detail"]


def test_voice_settings_validation_and_persistence(browser: Browser) -> None:
    response = browser.client.patch("/api/voice/settings", json={
        "language": "de", "tts_mode": "always", "tts_rate": 1.2, "wake_mode": "any_speech",
        "voices": {"ar": "Microsoft Hamed Online"},
    }, headers=browser.headers())
    prefs = response.json()["preferences"]
    assert prefs["language"] == "de" and prefs["tts_rate"] == 1.2 and prefs["wake_mode"] == "any_speech"
    assert prefs["voices"]["ar"] == "Microsoft Hamed Online"
    bad = browser.client.patch("/api/voice/settings", json={"tts_rate": 9}, headers=browser.headers())
    assert bad.status_code == 422
    unknown = browser.client.patch("/api/voice/settings", json={"listen_continuously": True}, headers=browser.headers())
    assert unknown.status_code == 422  # no continuous listening option exists


# ------------------------------------------------------------------ upload validation
def test_rejects_non_wav(tmp_path: Path) -> None:
    b = voice_browser(tmp_path)
    assert upload(b, b"\x1aE\xdf\xa3webm-bytes", engine="local_whisper", content_type="audio/webm").status_code == 415
    assert upload(b, b"not a wav file at all" * 10, engine="local_whisper").status_code == 415


def test_rejects_too_long_audio(tmp_path: Path) -> None:
    b = voice_browser(tmp_path, voice_max_seconds=5)
    response = upload(b, make_wav(6.0, rate=8000), engine="local_whisper")
    assert response.status_code == 413 and response.json()["error"]["code"] == "audio_too_long"


def test_rejects_oversized_body(tmp_path: Path) -> None:
    b = voice_browser(tmp_path)
    response = upload(b, b"RIFF" + b"\x00" * (4 * 1024 * 1024 + 10), engine="local_whisper")
    assert response.status_code == 413


def test_transcribe_requires_csrf(tmp_path: Path) -> None:
    b = voice_browser(tmp_path)
    response = b.client.post("/api/voice/transcribe?engine=local_whisper", content=make_wav(),
                             headers={"Origin": "http://127.0.0.1:8000", "Content-Type": "audio/wav"})
    assert response.status_code == 403


def test_browser_engine_is_not_server_side(tmp_path: Path) -> None:
    b = voice_browser(tmp_path)
    response = upload(b, make_wav())  # preference is "browser"
    assert response.status_code == 422 and response.json()["error"]["code"] == "voice_engine_not_server_side"


# ------------------------------------------------------------------ engines (mocked)
def test_local_whisper_transcription_with_auto_language(tmp_path: Path) -> None:
    b = voice_browser(tmp_path)
    response = upload(b, make_wav(1.5), engine="local_whisper")
    body = response.json()
    assert response.status_code == 200, body
    assert body["text"] == "كم الساعة الآن؟" and body["language"] == "ar" and body["external"] is False
    model = FakeWhisperModel.instances[0]
    assert model.size == "base" and model.compute_type == "int8"
    assert model.calls[0]["language"] is None and model.calls[0]["vad_filter"] is True
    events = b.get("/api/audit").json()["events"]
    assert any(e["event_type"] == "voice_transcribe" and e["tool"] == "local_whisper" and not e["external"]
               for e in events)
    assert b.get("/api/usage").json()["breakdown"] == []  # local: nothing external, nothing billed


def test_manual_language_override_is_passed_to_engine(tmp_path: Path) -> None:
    b = voice_browser(tmp_path)
    upload(b, make_wav(), engine="local_whisper", language="de")
    assert FakeWhisperModel.instances[0].calls[0]["language"] == "de"


def test_gemini_transcription_requires_consent_and_is_tracked(tmp_path: Path) -> None:
    transport = MockTransport(gemini_text("Wie spät ist es?", tokens=(60, 6)))
    b = voice_browser(tmp_path, gemini_api_key=GEMINI_KEY, voice_allow_external_audio=True, transport=transport)
    response = upload(b, make_wav(2.0), engine="gemini")
    body = response.json()
    assert response.status_code == 200, body
    assert body["text"] == "Wie spät ist es?" and body["language"] == "de" and body["external"] is True
    sent = transport.calls[0]["body"]["contents"][0]["parts"][1]["inlineData"]
    assert sent["mimeType"] == "audio/wav"
    assert transport.calls[0]["url"].endswith("/models/gemini-3.1-flash-lite:generateContent")
    usage = b.get("/api/usage").json()["breakdown"][0]
    assert usage["purpose"] == "stt" and usage["billed_cost_usd"] == 0.0
    events = b.get("/api/audit").json()["events"]
    assert any(e["event_type"] == "voice_transcribe" and e["external"] for e in events)


def test_gemini_transcription_without_consent_is_refused(tmp_path: Path) -> None:
    transport = MockTransport(gemini_text("x"))
    b = voice_browser(tmp_path, gemini_api_key=GEMINI_KEY, transport=transport)
    response = upload(b, make_wav(), engine="gemini")
    assert response.status_code == 409
    assert transport.calls == []  # no audio left the computer


# ------------------------------------------------------------------ chat integration
def test_voice_input_is_recorded_and_answered(browser: Browser) -> None:
    response = browser.client.post("/api/chat", json={
        "message": "كم الساعة؟", "input_mode": "voice", "stt_engine": "browser",
    }, headers=browser.headers())
    reply = response.json()
    assert response.status_code == 200 and reply["reply"].startswith("الساعة الآن")
    messages = browser.get(f"/api/sessions/{reply['session_id']}/messages").json()["messages"]
    assert messages[0]["source"] == "voice"
    events = browser.get("/api/audit").json()["events"]
    assert any(e["event_type"] == "voice_input" and e["tool"] == "browser" for e in events)


def test_language_override_reaches_real_provider(tmp_path: Path) -> None:
    transport = MockTransport(gemini_text("Es ist 4:25 Uhr."))
    b = voice_browser(tmp_path, provider="gemini", gemini_api_key=GEMINI_KEY, transport=transport)
    b.client.post("/api/chat", json={"message": "what time is it", "language": "de", "input_mode": "voice"},
                  headers=b.headers())
    assert "Reply in German" in transport.calls[0]["body"]["systemInstruction"]["parts"][0]["text"]


def test_invalid_voice_fields_rejected(browser: Browser) -> None:
    response = browser.client.post("/api/chat", json={"message": "hi", "input_mode": "telepathy"},
                                   headers=browser.headers())
    assert response.status_code == 422
