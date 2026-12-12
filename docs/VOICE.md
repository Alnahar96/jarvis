# Voice configuration guide

> 0.6.0: setup of hands-free voice, "Hey JARVIS", activation phrases, offline speech output and mute: [VOICE_SETUP.md](VOICE_SETUP.md).

Push-to-talk only: the microphone is open only between pressing the mic button (or Alt+M) and stopping
(button again) or cancelling (Esc / "Cancel recording"). There is no wake word and no continuous listening.
Raw audio is never stored. If voice fails, the text box keeps working.

## Speech-to-text engines
| Engine | Where it runs | Audio leaves the computer? | Arabic/German/English | Setup |
|---|---|---|---|---|
| **browser**, on-device (default when available) | Web Speech API with `processLocally` | No (one-time language-pack download from the browser vendor) | per language pack | Chrome/Edge 139+ per caniuse; JARVIS offers the download |
| **browser**, cloud | Web Speech API service | **Yes** → Google (Chrome) / Microsoft (Edge). Disclosure dialog first. | yes | none |
| **local_whisper** | this computer (CPU, faster-whisper) | No (model downloaded once from Hugging Face) | yes, automatic language detection | `pip install -e ".[voice]"`, `JARVIS_STT_ENGINE=local_whisper` |
| **gemini** | Google Gemini API | **Yes** → Google (free tier: may be used to improve products) | yes | key + `JARVIS_VOICE_ALLOW_EXTERNAL_AUDIO=true` |
| off | — | — | — | text only |

Language: **Settings → Voice → Spoken language** = Automatic or a fixed language (manual override). The
browser engine needs a language up front, so "Automatic" uses the UI language; Whisper and Gemini detect the
language from audio. The reply language follows the transcript (or the override).

Server engines receive **16 kHz mono WAV** produced in the browser (Web Audio API), ≤ 60 s (`JARVIS_VOICE_MAX_SECONDS`)
and ≤ 4 MB. WebM is not sent because it is not on Gemini's documented audio format list.

### Local Whisper on a low-performance laptop
- `JARVIS_WHISPER_MODEL=base` (default, smallest reasonable multilingual) or `small` (better Arabic, slower).
- `JARVIS_WHISPER_COMPUTE_TYPE=int8`, CPU only. First use downloads the model (~150 MB for `base`).
- The adapter was checked against faster-whisper 1.2.1's API; **transcription quality was not measured** here
  (the model download is blocked in the build workspace).

## Text-to-speech
Browser `speechSynthesis`. Settings → Voice: read replies aloud (never / after voice input / always),
rate, and a voice per language with a **Test** button. Voices marked ☁ are online voices (text goes to the
browser vendor). If no voice exists for a language, JARVIS says so and shows text only.

Windows: add voices via *Settings → Time & language → Speech → Add voices* (e.g. Arabic (Saudi Arabia),
German (Germany)). Edge additionally offers online "Natural" voices.

## Evaluation status (honest)
| Item | Status |
|---|---|
| Push-to-talk, cancel, stop speech, indicators, disclosure dialog | verified in headless Chrome 158 |
| Browser engine path (cloud + on-device), incl. `processLocally` and `available()` | verified with a stubbed recognizer; API presence verified on real Chrome 158 |
| MediaRecorder → WAV 16 kHz mono → upload → transcription → chat | verified with Chrome's fake microphone and a fake Whisper model (1.6 s, 25,920 frames) |
| TTS invocation, voice selection by language, Arabic text cleanup | verified with a stubbed speechSynthesis |
| **Real Arabic/German recognition accuracy, real voice quality** | **NOT evaluated** — needs your microphone, browser and installed voices (docs/ACCEPTANCE.md MAN-02/03) |
| Firefox | no SpeechRecognition by default per caniuse at the time of writing; use local Whisper there |
| Safari | not a target (Windows owner) |

Suggested manual protocol: 5 short Arabic and 5 German requests per engine (e.g. "كم الساعة؟",
"ذكرني بمراجعة مادة التكامل غدًا الساعة العاشرة", "Wie spät ist es?", "Erinnere mich morgen um 10 Uhr an die
Prüfung"); note word errors and whether the right task was created; record results in PROJECT_STATUS.md.
