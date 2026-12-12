# Feature implementation matrix - v0.6.1 (2026-12-12)

Classification (spec §61): **Real** = verified with real execution · **Partial** = implemented and partially
verified · **Sim** = verified using simulation · **Cred** = requires external credentials · **Win** = requires
manual Windows verification · **Blocked** = blocked by environmental restrictions · **None** = not implemented.

Environment of every result below: Linux build container (2 vCPU, no GPU, no microphone/speaker, no Windows,
virtual X display only, Hugging Face downloads blocked; GitHub and PyPI reachable). "Evidence" names the tests or
checks; `ui_check` = headless Chrome against a real server process. The whole specification's backlog with later
releases is in [DEVELOPMENT_ROADMAP.md](DEVELOPMENT_ROADMAP.md).

## §3 Hardware detection
| Feature | Status | Evidence / what is missing |
|---|---|---|
| CPU, RAM, swap, storage, network with source + certainty | Real (Linux) · Win | `test_v6_modes::test_hardware_profile*`; Windows registry probe first runs in W-17 |
| GPU and CUDA (usable only if a library enumerated it) | Partial · Win | negative path real here (no GPU); `nvidia-smi` parser with sample output (Sim); no GPU to test the positive path |
| Battery, charging, battery saver, power plan | Partial · Win | psutil path real (no battery here); Windows `GetSystemPowerStatus`/`powercfg` untested |
| Displays (position, size, DPI) | Sim · Win | `xrandr` parser with sample output; `EnumDisplayMonitors` untested (W-18) |
| Audio devices (browser report) | Sim | Chrome fake devices in `ui_check`; real devices MAN-20/MAN-24 |
| Ollama on this computer (models, GPU in use) | Sim · Win | mocked local HTTP; real Ollama MAN-16 |
| A failing probe is reported, never fatal | Real | `test_a_failing_probe_is_reported_not_fatal` |

## §4-5 Operating modes
| Feature | Status | Evidence / what is missing |
|---|---|---|
| Eco, Light, Hybrid, Power, Private, Auto with exact policies | Real | `test_v6_modes::test_six_modes*`, `test_switching_applies*` |
| Mode never changes permissions | Real | `test_switching_modes_never_changes_permissions` |
| Explicit `.env` values win | Real | `test_explicit_settings_win_over_modes` |
| Persistence across restart, legacy `standard` | Real | `test_mode_and_custom_profiles_survive_a_restart`, `test_legacy*` |
| Custom profiles (validated limits) | Real | `test_custom_profiles_are_validated` |
| Auto: recommendation, dwell time, never touches privacy/Private | Sim | injected hardware samples; behaviour on the laptop MAN-25 |
| Mode selection in top bar, quick window, tray, setup page | Real (browser) · Win (tray) | `ui_check` (39/39); tray W-21/MAN-28 |
| GPU use / `local_models` / VRAM budget per mode | **None** | recorded and shown only; JARVIS's own models run on the CPU (no GPU to test) |
| Private mode: every JARVIS egress point refuses + audits | Real | `test_v6_private::*` incl. socket-level monitor (no non-loopback connection attempted) |
| Private mode: running task pauses instead of switching provider | Real | `test_a_running_task_stops_using_the_cloud*` |
| Private mode on the laptop with the network connected | Win | MAN-26 |

## §6-8 Voice
| Feature | Status | Evidence / what is missing |
|---|---|---|
| Push-to-talk (0.5) | unchanged | MAN-02 |
| "Hey JARVIS" wake word, local (onnxruntime re-implementation of openWakeWord) | Partial | real models + inference on eSpeak speech (0.995-0.999; other speech 0.001; noise ≤ 0.12); **human voice: MAN-21** |
| Wake-word audio stream (WebSocket, session/CSRF/origin/loopback) | Real | `test_v6_voice::test_wake_stream_*`; real uvicorn + Chrome in `ui_check` |
| Hands-free: capture (AudioWorklet), VAD with noise tracking, end of speech, pre-roll | Partial | Node tests on the real module incl. real speech levels; Chrome fake microphone end to end; **real microphone: MAN-22** |
| Barge-in (speaking over JARVIS stops it) | Sim | unit test; acoustic echo with speakers MAN-22 |
| Activation phrases AR/DE/EN | Partial · Blocked | phrase matching real; local Whisper recognition mocked (model download blocked here); MAN-23 |
| Hands-free never uploads audio to a cloud engine | Real | `test_hands_free_never_sends_audio_to_a_cloud_engine` |
| Offline speech output: eSpeak NG AR/DE/EN | Real | synthesis measured (1-3 ms per sentence); played in Chrome (`ui_check`); listening quality MAN-24 |
| Windows voices (System.Speech) | Win | text passed out-of-band (tested with a fake runner); W-19 |
| Sentence-by-sentence output, first-audio metric | Real | `ui_check` (first audio 48-56 ms with eSpeak) |
| Microphone/speaker selection, reconnect, fallback | Partial | code + Chrome fake device; real device switching MAN-24 |
| Global mute (dashboard, quick window, tray, hotkey) | Real · Win (hotkey/tray) | `test_global_mute*`, `ui_check`, `test_v6_desktop` |
| Latency metrics (STT, first audio, end of speech, interrupt) | Real | `ui_check`, Settings -> Voice |
| Real local Whisper latency on the laptop | Blocked · Win | model download blocked here; MAN-04/MAN-22 |
| Mixed languages inside one utterance | None | Whisper's per-utterance language detection only |
| Streaming speech recognition (words while you speak) | None | recognition runs once per utterance after end of speech |

## §9-10, §12 Screen awareness and screen privacy
| Feature | Status | Evidence / what is missing |
|---|---|---|
| Capture: active window, named window, monitor, region, all screens | Sim · Win | fake capture backend; virtual-screen coordinates; real Windows capture + DPI MAN-27 |
| Monitor list | Sim · Win | W-18 |
| Excluded apps (password managers, sign-in always) + owner list; masked **before OCR** | Partial | real Tesseract OCR on fake screens: hidden text never read; window list from the simulated desktop |
| Sensitive regions always blacked out | Partial | same |
| Local structured description (window, UI elements, text, errors, dialogs) | Partial | real OCR; UI Automation simulated (MockDesktop) |
| Error detection (tracebacks + messages/dialogs EN/DE/AR) | Real | text level, `test_v6_screen`, `screen_errors` |
| Screenshot comparison (changed regions, text, new errors) | Real | real images and OCR |
| Owner-started screen watch (memory only, mode policy, STOP, banner) | Real (logic) · Sim (capture) | `test_v6_screen::test_watch_*`, `ui_check` |
| Cloud screenshot analysis blocked in Private | Real | `test_private_mode_hides_cloud_screenshot_analysis*` |
| Guidance without control (explain an error on screen) | Partial · Cred | local description real; cloud explanation needs a key (MAN-12) |
| Visual highlighting of screen regions | None | positions are returned (`locate_on_screen`, comparison regions); nothing is drawn on screen |

## §37-38 Desktop experience and dashboard
| Feature | Status | Evidence / what is missing |
|---|---|---|
| Tray icon (menu: open, quick window, mode, mute, stop watch, STOP, quit) | Sim · Win | fakes + pystray dummy backend; W-21, MAN-28 |
| Global hotkeys (RegisterHotKey; conflicts reported, not stolen) | Sim · Win | fake backend; W-20, MAN-28 |
| Quick window `/quick` | Real | `ui_check` |
| STOP reachable inside every dialog | Real | `ui_check` |
| Windows toast notifications | None | not in 0.6.0 |
| Start with Windows, floating assistant window | None | the quick window is an ordinary app window |
| Dashboard: mode bar, privacy badge, resource meter, System dialog, hands-free and mute buttons, screen panel | Real | `ui_check` (39 checks) |
| Setup page: operating-mode step with recommendation | Real | `ui_check` |

## §50-52 Resource management foundation
| Feature | Status | Evidence / what is missing |
|---|---|---|
| Sampling (CPU, RAM, swap, battery) at the mode's interval | Real (Linux) · Win | ~0.6 ms per sample here |
| Pressure levels, background pause, one task at a time, busy refusal | Sim | injected samples, `test_v6_resources::*` |
| Running task never interrupted by pressure | Sim | pressure injected between model calls |
| Idle model unloading (speech, embeddings) and Ollama unload at critical | Partial | real unload of the in-process models; Ollama via mocked local HTTP |
| Light mode cost of 0.6 | Real | idle 61.6 MB vs 59.4 MB (0.5.1); no optional library loaded in Light |
| Real pressure on the laptop | Win | MAN-25 |

## What requires what
- **External credentials**: Gemini key (cloud reasoning, cloud speech recognition, cloud screenshot analysis).
- **Downloads**: wake-word models (~3 MB, GitHub, `install.ps1 -HandsFree`); local Whisper model (~150 MB for
  `base`, Hugging Face, `install.ps1 -Voice`); multilingual search model (optional).
- **User configuration**: operating mode; excluded apps and sensitive regions; hands-free style; hotkeys (`.env`).
- **Stronger hardware**: GPU acceleration for JARVIS's own models is not implemented; Ollama with larger models
  benefits from a GPU; everything in 0.6.0 runs on the reference laptop's CPU.
- **Not tested at all here**: Windows tray, hotkeys, SAPI voices, Windows hardware/monitor probes, real microphone
  and speakers, real local Whisper, real GPU.

## §36, §53 Windows diagnostics and repair (0.6.1)
| Feature | Status | Evidence / what is missing |
|---|---|---|
| Doctor checks (Python, packages, native libraries, .env, folder, port, processes, database, components) | Real (Linux) · Win | `python -m app.doctor` runs here; `test_v61_doctor` |
| GPU/driver, microphones/speakers, microphone privacy, execution policy, long paths, Controlled Folder Access | Sim · Win | canned CIM/registry/PowerShell output; first real run in Windows CI and MAN-29 |
| Guided repair with previews (nothing changes before `--apply`; process stops always ask) | Real (Linux) | repairs applied to a temporary copy in tests; `doctor.ps1` itself untested (no PowerShell here) |
| Crash reports (process, thread, HTTP) with redaction | Real | real HTTP 500 and a real thread crash in a child process |
| Export package for VS Code | Real | redaction verified with planted secrets |
