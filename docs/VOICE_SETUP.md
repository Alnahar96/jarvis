# Voice setup (0.6.0)

Engine details and the evaluation history are in [VOICE.md](VOICE.md). This page is the setup guide for the
0.6 voice features: hands-free conversation, "Hey JARVIS", activation phrases, offline speech output, mute.

## What is new in 0.6
| Feature | Where it runs | Needs |
|---|---|---|
| Push-to-talk (🎤, Alt+M) | browser (on-device) or this computer (local Whisper) or Gemini (with consent) | unchanged from 0.5 |
| **Hands-free** (🎧): JARVIS listens, notices when you stop talking, answers, listens again | voice detection in the browser; recognition **only on this computer** (local Whisper) | `install.ps1 -Voice` (local Whisper) |
| **"Hey JARVIS"** wake word | this computer (openWakeWord models on onnxruntime) | `install.ps1 -HandsFree`, Hybrid or Power mode |
| **Activation phrases** in Arabic/German/English ("يا جارفس", "Hallo JARVIS", "Hey JARVIS") | this computer (local Whisper) | local Whisper |
| **Interrupting** JARVIS while it speaks (barge-in) | browser | speakers + browser echo cancellation, or headphones |
| **Sentence-by-sentence speech output** | browser voices, or **eSpeak NG** / **Windows voices** on this computer | eSpeak: `install.ps1 -HandsFree`; Windows voices: built in |
| **Global microphone mute** (🔈/🔇, Ctrl+Alt+M, tray) | everywhere: closes the microphone and the server refuses audio | - |
| Microphone and speaker selection | browser | - |

Hands-free never sends audio to a cloud service: it hears whatever is said near the microphone (TV, other
people), so recognition stays on this computer. The server enforces this too (`hands_free_needs_local_engine`).
Use push-to-talk if you want cloud recognition.

## Optional Gemini Live speech-to-speech
Gemini Live is an optional hands-free mode; **Standard** remains the default and keeps your existing speech
recognition and Naayf/selected output voice. To use Live:
1. In Settings -> Voice -> **Speech mode**, choose **Gemini Live**. The option requires a configured Gemini API key
   and a mode that allows both cloud AI and external audio; Private mode blocks it.
2. Press 🎧 to start. Audio streams directly from the browser microphone to Google's Gemini Live API only while
   the visible recording indicator is on. Press 🎧 again or mute to stop.

The backend issues a one-use, short-lived token constrained to the JARVIS Live session setup; the Gemini API key
is never sent to the browser. Gemini generates the spoken audio directly, so Naayf is not used during a Live
session. For requests that need actions or information, Gemini Live calls JARVIS's normal tool runner. JARVIS only
offers tools enabled for the current operating mode and applies the same permissions, owner confirmations, and STOP
controls as Standard mode; Gemini Live does not get direct computer or plugin access. Requests and replies sent
through the tool runner are saved in JARVIS chat history, but raw audio and the Live transcript are not. The session
stops automatically after nine minutes, and Gemini API charges may apply (Live usage is not included in JARVIS's
token usage estimates).

Selecting Live is a separate, explicit preference; it does not change the default mode or enable cloud audio in
Private mode. Push-to-talk and the existing local/Naayf workflow remain available by switching back to **Standard**.

## Install
```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1 -Voice -HandsFree
```
- `-Voice`: local Whisper (`faster-whisper`; the first use downloads the model, ~150 MB for `base`).
- `-HandsFree`: onnxruntime + numpy + websockets (wake word and its audio stream), eSpeak NG (`espeakng-loader`,
  ~10 MB) and the tray icon (`pystray`); then downloads the three wake-word models (~3 MB) from the openWakeWord
  GitHub release v0.5.1 and checks their SHA-256 (`scripts\wakeword_model.py fetch`; `verify` re-checks).

Licences: the "Hey JARVIS" model is **CC BY-NC-SA 4.0** (non-commercial use - fine for a personal assistant);
eSpeak NG is GPL-3.0 (a separate library loaded at runtime). Both run fully offline once installed.

Light mode does not load any of these libraries until you use the feature.

## Use hands-free
1. Choose a mode that allows it: **Light** and **Private** (hands-free, no wake word), **Hybrid** or **Power**
   (hands-free and "Hey JARVIS"). Eco is push-to-talk only.
2. Settings -> Voice -> **Hands-free button**:
   - *Listen right away* - JARVIS starts listening when you press 🎧 and keeps the conversation going; after 30 s
     without speech it closes the microphone by itself;
   - *Wait for "Hey JARVIS" (local)* - only the wake-word detector hears the microphone until you say the name;
   - *Wait for an activation phrase* - for Arabic/German names; each utterance is checked by local Whisper;
   - *Wait for any speech* - any recognized speech makes JARVIS say "كيف أقدر أساعدك؟", then listen for your request.
     This can react to speech from a TV or other people; recognition stays local.
3. Press 🎧. While the microphone is open a red indicator says so ("Listening", "Waiting for speech or activation").
   Press 🎧 again, *Cancel* on the indicator, Esc, or 🔈 (mute) to close it.
4. With *Wait for any speech*, the first utterance only triggers the greeting; say your request afterward.
   JARVIS then listens for up to 30 seconds. In the other modes, speak; after a short pause (Settings -> *End of
   speech after silence*, default 900 ms) JARVIS sends what you said. Start talking while JARVIS answers and it
   stops speaking and listens.

Tuning: *Voice detection* (higher = you must speak louder; helps in noisy rooms), *End of speech after silence*
(raise it if JARVIS cuts you off), `JARVIS_WAKE_THRESHOLD` in `.env` (default 0.5; higher = fewer false
activations, more misses).

## Speech output
Settings -> Voice -> **Speech output**:
- *Browser voices* (default): as in 0.5. In Private mode only voices that run on this computer are used (Edge's
  "Online" voices send text to Microsoft).
- *eSpeak NG*: offline, Arabic/German/English, robotic but fast (~1-3 ms per sentence measured here).
- *Windows voices*: Windows speech on this computer. JARVIS uses Windows OneCore for installed Arabic voices such
  as Microsoft Naayf, and System.Speech for German and English.

Long answers are spoken sentence by sentence, so speech starts after the first sentence instead of after the whole
reply. The speaker choice applies to eSpeak and Windows voices; browser voices use the system output.

## Privacy and limits
- The wake word runs on the JARVIS server process on this computer. The browser streams 16 kHz audio to it over a
  local WebSocket (127.0.0.1 only, same session, CSRF and origin checks as the dashboard) only while hands-free is
  on; nothing is stored. Each stream is limited to one hour (the browser opens a new one while hands-free stays
  on); it ends on mute, when you stop hands-free, or when the mode no longer allows it.
- Audio, transcripts and metrics are not written to disk; latency metrics are kept in memory for the session
  (Settings shows them).
- **Not verified with a real human voice**: the build environment has no microphone. "Hey JARVIS" was tested with
  synthetic speech (eSpeak NG: scores 0.995-0.999; "Good morning, how are you" 0.001; random noise at most 0.12;
  "Hallo Jarvis" 0.54, borderline). Hit rate and false activations with your voice, room and microphone are
  manual checks MAN-21 ... MAN-24 in [ACCEPTANCE.md](ACCEPTANCE.md).
- Barge-in with loudspeakers depends on the browser's echo cancellation; with headphones it is reliable.

## Troubleshooting
| Message | Fix |
|---|---|
| "Hands-free only uses speech recognition on this computer" | `install.ps1 -Voice` (local Whisper) |
| "'Hey JARVIS' is not installed" | `install.ps1 -HandsFree`, or `.venv\Scripts\python scripts\wakeword_model.py fetch` |
| "not part of this operating mode" | switch to Hybrid or Power (top bar) |
| "The microphone is muted" | press 🔇 or Ctrl+Alt+M |
| Device names missing in Settings | allow the microphone once (press 🎤) - browsers hide names until then |
| JARVIS cuts you off | raise *End of speech after silence* |
| JARVIS reacts to the TV | raise *Voice detection*; for the wake word raise `JARVIS_WAKE_THRESHOLD` |
