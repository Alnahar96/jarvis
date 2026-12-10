"""Milestone final acceptance scenario - END TO END WITH MOCKS.

Spoken request (Arabic or German) -> speech-to-text -> real provider (Gemini, mocked HTTP) -> relevant
authorized memories retrieved -> specialized agent selected -> permitted task executed -> result stored
-> reply in the user's language -> every step traceable in the audit log.

MOCKED here: the microphone/audio content (a WAV tone), the Whisper model (fake transcript) and the Gemini
HTTP API (scripted responses). Text-to-speech runs in the browser and is checked in the UI test, not here.
A live run needs the owner's microphone, browser and API key (docs/ACCEPTANCE.md).
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from app.main import create_app

from .conftest import Browser, FakeClock, make_settings
from .mocks import GEMINI_KEY, MockTransport, gemini_call, gemini_text
from .test_voice import make_wav

SCENARIOS = {
    "ar": {
        "spoken": "ذكرني بمراجعة مادة التكامل غدا الساعة العاشرة",
        "memory": "أفضّل الردود القصيرة باللغة العربية",
        "title": "مراجعة مادة التكامل",
        "reply": "تم. أضفت تذكيرًا لمراجعة مادة التكامل غدًا الساعة العاشرة.",
        "language": "Arabic",
    },
    "de": {
        "spoken": "Erinnere mich morgen um 10 Uhr an die Statistik-Prüfung",
        "memory": "Ich bevorzuge kurze Antworten auf Deutsch",
        "title": "Statistik-Prüfung",
        "reply": "Erledigt: Erinnerung an die Statistik-Prüfung morgen um 10 Uhr.",
        "language": "German",
    },
}


@pytest.mark.parametrize("lang", ["ar", "de"])
def test_spoken_request_end_to_end(tmp_path: Path, lang: str) -> None:
    scenario = SCENARIOS[lang]

    class Whisper:
        def __init__(self, *args: object, **kwargs: object) -> None:
            pass

        def transcribe(self, audio, language=None, beam_size=1, vad_filter=True):  # noqa: ANN001
            return iter([SimpleNamespace(text=scenario["spoken"])]), SimpleNamespace(language=lang,
                                                                                    language_probability=0.95)

    transport = MockTransport(
        gemini_call("create_task", {"title": scenario["title"], "due_at": "2026-12-11T10:00:00"}),
        gemini_text(scenario["reply"]),
    )
    settings = make_settings(tmp_path, provider="gemini", gemini_api_key=GEMINI_KEY)
    b = Browser(create_app(settings, transport=transport, clock=FakeClock(), whisper_factory=Whisper))

    # an authorized (shared) preference memory and a private one that must NOT reach the cloud
    shared = b.client.post("/api/memories", json={"content": scenario["memory"], "category": "preference",
                                                  "allow_external": True}, headers=b.headers()).json()
    b.client.post("/api/memories", json={"content": "Private: my exam room number is 4711", "category": "project"},
                  headers=b.headers())

    # 1) spoken request -> transcript (local engine, automatic language detection)
    stt = b.client.post("/api/voice/transcribe?engine=local_whisper&language=auto", content=make_wav(2.0),
                        headers={**b.headers(), "Content-Type": "audio/wav"}).json()
    assert stt["text"] == scenario["spoken"] and stt["language"] == lang and stt["external"] is False

    # 2) transcript -> chat (voice input)
    reply = b.client.post("/api/chat", json={"message": stt["text"], "input_mode": "voice",
                                             "stt_engine": "local_whisper"}, headers=b.headers()).json()

    # 3) interpreted by the configured real provider, with only the authorized memory in context
    system = transport.calls[0]["body"]["systemInstruction"]["parts"][0]["text"]
    assert f"Reply in {scenario['language']}" in system
    assert scenario["memory"] in system and "4711" not in system
    assert [m["id"] for m in reply["memories_used"]] == [shared["memory_id"]]

    # 4) specialized agent selected, permitted task executed
    assert reply["agents"][0]["agent"] == "personal_assistant" and reply["agents"][0]["status"] == "ok"
    assert reply["actions"][0]["tool"] == "create_task" and reply["actions"][0]["status"] == "ok"
    task = b.get("/api/tasks").json()["tasks"][0]
    assert task["title"] == scenario["title"] and task["due_at"] == "2026-12-11T09:00:00+00:00"  # Berlin -> UTC

    # 5) result stored as task memory; reply in the user's language from the real provider
    task_memories = b.get("/api/memories?category=task").json()["memories"]
    assert task_memories[0]["content"].startswith(f"Created task #1: {scenario['title']}")
    assert reply["reply"] == scenario["reply"] and reply["provider"]["name"] == "gemini"

    # 6) traceable: the audit trail contains every step in order, without content
    events = list(reversed(b.get("/api/audit?limit=100").json()["events"]))
    trail = [e["event_type"] for e in events if e["event_type"] not in ("memory_write",) or e["tool"] == "episodic"]
    expected = ["voice_transcribe", "voice_input", "agent_route", "memory_retrieval", "provider_call",
                "tool_call", "provider_call", "agent_run", "memory_write"]
    cursor = 0
    for step in expected:  # each step appears after the previous one
        cursor = trail.index(step, cursor) + 1
    assert scenario["spoken"] not in str(events) and scenario["title"] not in str(events)
    # one chat request id ties the whole turn together
    turn = {e["event_type"] for e in events if e["request_id"] == reply["request_id"]}
    assert set(expected[1:]) <= turn, turn
