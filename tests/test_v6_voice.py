"""0.6.0 Phase B (server side): wake word, activation phrases, local text-to-speech, mute, metrics.

Real execution here: the openWakeWord ONNX models run on the CPU, eSpeak NG synthesizes speech. "Hey Jarvis" is a
SYNTHETIC voice (eSpeak) - a human voice on a real microphone is a manual check (MAN-21).
"""

from __future__ import annotations

import io
import json
import os
import shutil
import time
import wave
from pathlib import Path
from typing import Any

import pytest

from app.voice.tts import WindowsSapiTTS, clean_for_speech, split_sentences
from app.voice.wakeword import MODEL_FILES, WakeWordDetector, match_phrase, normalize_phrase, verify_models
from tests.conftest import Browser, ORIGIN, make_settings
from tests.mocks import GEMINI_KEY, MockTransport
from tests.v3helpers import V3

CACHE = Path(os.environ.get("JARVIS_TEST_MODEL_CACHE", Path.home() / ".cache" / "jarvis-test-models")) / "wakeword"


@pytest.fixture(scope="session")
def wake_models() -> Path:
    if verify_models(CACHE) is None:
        return CACHE
    try:
        import subprocess
        import sys

        env = {**os.environ, "JARVIS_DATA_DIR": str(CACHE.parent.parent / "data")}
        subprocess.run([sys.executable, "scripts/wakeword_model.py", "fetch"], check=True, timeout=180, env=env,
                       capture_output=True, cwd=Path(__file__).resolve().parents[1])
        fetched = CACHE.parent.parent / "data" / "models" / "wakeword"
        CACHE.mkdir(parents=True, exist_ok=True)
        for name in MODEL_FILES:
            shutil.copyfile(fetched / name, CACHE / name)
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"wake-word models not available and not downloadable here: {exc}")
    if verify_models(CACHE) is not None:
        pytest.skip("wake-word models could not be verified")
    return CACHE


def espeak_pcm16k(text: str, lang: str = "en", rate: int = 165) -> bytes:
    pytest.importorskip("espeakng_loader")
    import numpy as np

    from app.voice.espeak import engine

    with wave.open(io.BytesIO(engine().synth(text, lang, rate))) as w:
        sr = w.getframerate()
        x = np.frombuffer(w.readframes(w.getnframes()), "<i2").astype(np.float32)
    n = int(len(x) * 16000 / sr)
    y = np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x).astype(np.int16)
    silence = np.zeros(16000, dtype=np.int16)
    return np.concatenate([silence, y, silence]).tobytes()


# ====================================================================== wake word (real models, real CPU)
def test_wake_word_detects_a_synthetic_hey_jarvis_and_ignores_other_speech(wake_models: Path) -> None:
    import numpy as np

    detector = WakeWordDetector(wake_models)
    assert max(detector.process(espeak_pcm16k("Hey Jarvis"))) >= 0.5
    for other in ("Good morning, how are you", "Open the file please"):
        detector.reset()
        assert max(detector.process(espeak_pcm16k(other))) < 0.5, other
    detector.reset()
    noise = (np.random.default_rng(3).standard_normal(16000 * 5) * 1200).astype(np.int16).tobytes()
    assert max(detector.process(noise)) < 0.5


def test_wake_word_cost_and_streaming_in_small_chunks(wake_models: Path) -> None:
    detector = WakeWordDetector(wake_models)
    pcm = espeak_pcm16k("Hey Jarvis")
    started = time.perf_counter()
    scores: list[float] = []
    for i in range(0, len(pcm), 2048):  # odd-sized chunks, as a browser sends them
        scores += detector.process(pcm[i:i + 2048])
    seconds_of_audio = len(pcm) / 2 / 16000
    cost = (time.perf_counter() - started) / seconds_of_audio
    assert max(scores) >= 0.5
    assert cost < 0.25, f"{cost * 1000:.0f} ms CPU per second of audio"  # measured here: ~20 ms


def test_tampered_models_are_refused(tmp_path: Path, wake_models: Path) -> None:
    for name in MODEL_FILES:
        shutil.copyfile(wake_models / name, tmp_path / name)
    assert verify_models(tmp_path) is None
    (tmp_path / "hey_jarvis_v0.1.onnx").write_bytes(b"not a model")
    assert "SHA-256" in (verify_models(tmp_path) or "")


# ====================================================================== activation phrases (AR / DE / EN)
@pytest.mark.parametrize("utterance,command", [
    ("Hey JARVIS, wie spät ist es?", "wie spät ist es"),
    ("Hallo Jarvis öffne den Ordner", "öffne den ordner"),
    ("يَا جَارْفِس افتح الملف", "افتح الملف"),
    ("يا جارفيس، ما الطقس؟", "ما الطقس"),
    ("jarvis", ""),
])
def test_activation_phrases_in_three_languages(utterance: str, command: str) -> None:
    matched, rest = match_phrase(utterance)
    assert matched and rest == normalize_phrase(command)


def test_no_activation_in_the_middle_of_a_sentence() -> None:
    assert match_phrase("ich habe Jarvis gestern gesehen") == (False, "")
    assert match_phrase("Hey Siri") == (False, "")


def _fake_whisper(text: str) -> Any:
    class Model:
        def __init__(self, *a: Any, **k: Any) -> None:
            pass

        def transcribe(self, *a: Any, **k: Any) -> tuple[list, Any]:
            segment = type("S", (), {"text": text})()
            return [segment], type("Info", (), {"language": "ar", "language_probability": 0.97})()

    return Model


def _wav(seconds: float = 1.0) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b"\0\0" * int(16000 * seconds))
    return out.getvalue()


def test_activation_phrase_check_uses_local_recognition_only(tmp_path: Path) -> None:
    env = V3(tmp_path)
    voice = env.app.state.services.voice
    voice.engines["local_whisper"]._factory = _fake_whisper("يا جارفس افتح التقويم")
    headers = {**env.b.headers(), "Content-Type": "audio/wav"}
    response = env.b.client.post("/api/voice/transcribe?purpose=wake", content=_wav(), headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["wake"] is True and body["command"] == "افتح التقويم" and body["external"] is False
    cloud = env.b.client.post("/api/voice/transcribe?purpose=wake&engine=gemini", content=_wav(), headers=headers)
    assert cloud.status_code == 409 and cloud.json()["error"]["code"] == "wake_phrase_needs_local_engine"


def test_hands_free_never_sends_audio_to_a_cloud_engine(tmp_path: Path) -> None:
    """Hands-free hears whatever is said near the microphone (TV, other people): spec - no continuous upload of
    microphone audio to cloud services. Push-to-talk may still use cloud recognition (with consent)."""
    env = V3(tmp_path)
    voice = env.app.state.services.voice
    voice.engines["local_whisper"]._factory = _fake_whisper("wie spät ist es")
    headers = {**env.b.headers(), "Content-Type": "audio/wav"}
    cloud = env.b.client.post("/api/voice/transcribe?engine=gemini&handsfree=true", content=_wav(), headers=headers)
    assert cloud.status_code == 409 and cloud.json()["error"]["code"] == "hands_free_needs_local_engine"
    local = env.b.client.post("/api/voice/transcribe?handsfree=true", content=_wav(), headers=headers)
    assert local.status_code == 200 and local.json()["external"] is False
    assert local.json()["text"] == "wie spät ist es"


# ====================================================================== wake-word stream (WebSocket)
def _ws(env: V3, path: str = "/api/voice/wake", origin: str = ORIGIN, cookie: bool = True):
    """Like a browser: real host, the page's origin and its session cookie (the test client sends neither by
    itself over WebSockets)."""
    from app.security import COOKIE_NAME

    headers = {"origin": origin}
    if cookie:
        headers["cookie"] = f"{COOKIE_NAME}={env.b.client.cookies.get(COOKIE_NAME)}"
    return env.b.client.websocket_connect("ws://127.0.0.1:8000" + path, headers=headers)


def test_wake_stream_refuses_without_csrf_or_from_another_origin(tmp_path: Path) -> None:
    from starlette.websockets import WebSocketDisconnect

    env = V3(tmp_path)
    for bad in ({"origin": "http://evil.example"}, {"cookie": False}):
        with pytest.raises(WebSocketDisconnect):
            with _ws(env, **bad) as ws:  # type: ignore[arg-type]
                ws.receive_json()
    with _ws(env) as ws:
        ws.send_text(json.dumps({"csrf": "wrong"}))
        with pytest.raises(WebSocketDisconnect):
            ws.receive_json()


def test_wake_stream_follows_mode_and_mute(tmp_path: Path) -> None:
    env = V3(tmp_path)  # Light: wake-word listening is not part of the mode
    with _ws(env) as ws:
        ws.send_text(json.dumps({"csrf": env.b.csrf}))
        assert ws.receive_json()["error"] == "wake_word_not_allowed"
    env.hub.modes.select("hybrid")
    env.b.client.put("/api/voice/mute", json={"muted": True}, headers=env.b.headers())
    with _ws(env) as ws:
        ws.send_text(json.dumps({"csrf": env.b.csrf}))
        assert ws.receive_json()["error"] == "microphone_muted"


def test_wake_stream_detects_hey_jarvis_end_to_end(tmp_path: Path, wake_models: Path) -> None:
    env = V3(tmp_path)
    target = Path(env.settings.data_path("models")) / "wakeword"
    target.mkdir(parents=True, exist_ok=True)
    for name in MODEL_FILES:
        shutil.copyfile(wake_models / name, target / name)
    env.hub.modes.select("hybrid")
    pcm = espeak_pcm16k("Hey Jarvis")
    with _ws(env) as ws:
        ws.send_text(json.dumps({"csrf": env.b.csrf}))
        assert ws.receive_json()["ready"] is True
        for i in range(0, len(pcm), 4096):
            ws.send_bytes(pcm[i:i + 4096])
        message = ws.receive_json()
    assert message["wake"] is True and message["score"] >= 0.5
    with env.hub.db.read() as conn:
        events = [r[0] for r in conn.execute("SELECT status FROM audit_events WHERE event_type = 'wake_stream'")]
    assert events[:1] == ["started"]


# ====================================================================== speech output
def test_local_speech_output_in_three_languages(tmp_path: Path) -> None:
    pytest.importorskip("espeakng_loader")
    env = V3(tmp_path)
    env.hub.modes.select("private")  # local engine: allowed in private mode
    for lang, text in (("ar", "مرحبا، هذا اختبار."), ("de", "Guten Tag, das ist ein Test."), ("en", "Hello.")):
        response = env.b.client.post("/api/voice/speak", json={"text": text, "lang": lang, "engine": "espeak"},
                                     headers=env.b.headers())
        assert response.status_code == 200 and response.headers["content-type"] == "audio/wav"
        with wave.open(io.BytesIO(response.content)) as w:
            assert w.getnframes() / w.getframerate() > 0.3, lang


def test_windows_speech_passes_text_out_of_band() -> None:
    seen: dict[str, Any] = {}

    def runner(args: list[str], *, env: dict[str, str], **kwargs: Any) -> Any:
        seen["args"], seen["env"] = args, env
        Path(env["JARVIS_TTS_OUT"]).write_bytes(b"RIFF....WAVE")
        return type("Done", (), {"returncode": 0})()

    tts = WindowsSapiTTS(runner=runner)
    tts.availability = lambda: None  # type: ignore[method-assign]
    text = 'Hallo"; Remove-Item C:\\ -Recurse; "'
    assert tts.synth(text, "de", rate=0.9) == b"RIFF....WAVE"
    assert seen["env"]["JARVIS_TTS_TEXT"] == text and all(text not in a for a in seen["args"])
    assert seen["env"]["JARVIS_TTS_LANG"] == "de"
    assert seen["env"]["JARVIS_TTS_RATE"] == "0.9"


def test_sentences_for_streamed_speech() -> None:
    reply = "Erledigt. Ich habe **zwei** Dateien erstellt: [Bericht](https://x.y/z). Möchtest du mehr? Ja."
    assert split_sentences(reply) == ["Erledigt. Ich habe zwei Dateien erstellt: Bericht.", "Möchtest du mehr? Ja."]
    assert "```" not in clean_for_speech("Code:\n```py\nprint(1)\n```\nfertig")


# ====================================================================== mute and measurements
def test_global_mute_blocks_server_transcription(tmp_path: Path) -> None:
    env = V3(tmp_path)
    voice = env.app.state.services.voice
    voice.engines["local_whisper"]._factory = _fake_whisper("hallo")
    assert env.b.client.put("/api/voice/mute", json={"muted": True}, headers=env.b.headers()).json()["muted"]
    assert env.b.get("/api/voice/config").json()["muted"] is True
    headers = {**env.b.headers(), "Content-Type": "audio/wav"}
    refused = env.b.client.post("/api/voice/transcribe?engine=local_whisper", content=_wav(), headers=headers)
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "microphone_muted"
    env.b.client.put("/api/voice/mute", json={"muted": False}, headers=env.b.headers())
    ok = env.b.client.post("/api/voice/transcribe?engine=local_whisper", content=_wav(), headers=headers)
    assert ok.status_code == 200
    metrics = env.b.get("/api/voice/metrics").json()["metrics"]
    assert metrics["stt_latency_ms:local_whisper"]["n"] == 1  # measured on the server


def test_browser_metrics_are_validated(tmp_path: Path) -> None:
    env = V3(tmp_path)
    post = lambda body: env.b.client.post("/api/voice/metrics", json=body, headers=env.b.headers())  # noqa: E731
    assert post({"kind": "first_audio_ms", "value": 420, "engine": "browser"}).status_code == 200
    assert post({"kind": "interrupt_ms", "value": 95}).status_code == 200
    assert post({"kind": "made_up", "value": 1}).status_code == 422
    assert post({"kind": "interrupt_ms", "value": -5}).status_code == 422
    summary = env.b.get("/api/voice/metrics").json()["metrics"]
    assert summary["first_audio_ms:browser"]["median"] == 420


def test_gemini_live_requires_opt_in_and_issues_a_constrained_token(tmp_path: Path) -> None:
    from app.main import create_app
    from app.providers.http import HttpResponse

    transport = MockTransport(HttpResponse(200, {
        "name": "auth_tokens/live-test-token",
        "expireTime": "2027-01-01T00:15:00Z",
    }))
    app = create_app(make_settings(tmp_path, gemini_api_key=GEMINI_KEY), transport=transport)
    browser = Browser(app)
    app.state.services.hub.modes.select("hybrid")

    assert browser.get("/api/voice/config").json()["preferences"]["speech_mode"] == "standard"
    refused = browser.client.post("/api/voice/live-token", json={}, headers=browser.headers())
    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "gemini_live_not_selected"
    assert transport.calls == []

    saved = browser.client.patch("/api/voice/settings", json={"speech_mode": "gemini_live"},
                                 headers=browser.headers())
    assert saved.status_code == 200
    issued = browser.client.post("/api/voice/live-token", json={}, headers=browser.headers())
    assert issued.status_code == 200, issued.text
    body = issued.json()
    assert body["token"] == "auth_tokens/live-test-token"
    assert body["model"] == "gemini-4-live"
    assert body["setup"]["generationConfig"]["responseModalities"] == ["AUDIO"]
    assert "systemInstruction" in body["setup"]
    declarations = body["setup"]["tools"][0]["functionDeclarations"]
    assert declarations[0]["name"] == "jarvis_request"
    assert declarations[0]["behavior"] == "BLOCKING"
    assert declarations[0]["parameters"]["required"] == ["request"]

    call = transport.calls[0]
    assert call["url"] == "https://generativelanguage.googleapis.com/v1beta/auth_tokens"
    assert call["headers"]["x-goog-api-key"] == GEMINI_KEY
    assert GEMINI_KEY not in call["url"] and GEMINI_KEY not in issued.text
    constrained = call["body"]["bidiGenerateContentSetup"]
    assert constrained == body["setup"]
    assert call["body"]["uses"] == 1
    assert call["body"]["newSessionExpireTime"]


def test_gemini_live_token_is_blocked_in_private_mode(tmp_path: Path) -> None:
    from app.main import create_app
    from app.providers.http import HttpResponse

    transport = MockTransport(HttpResponse(200, {"name": "auth_tokens/should-not-be-requested"}))
    app = create_app(make_settings(tmp_path, gemini_api_key=GEMINI_KEY), transport=transport)
    browser = Browser(app)
    app.state.services.hub.modes.select("private")
    saved = browser.client.patch("/api/voice/settings", json={"speech_mode": "gemini_live"},
                                 headers=browser.headers())
    assert saved.status_code == 200
    response = browser.client.post("/api/voice/live-token", json={}, headers=browser.headers())
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "blocked_by_private_mode"
    assert transport.calls == []
