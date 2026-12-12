# ADR 0024 - "Hey JARVIS" with openWakeWord models on onnxruntime, streamed over a local WebSocket (0.6.0)

## Status
Accepted (0.6.0).

## Context
Hands-free use needs a wake word that runs locally on an older CPU, does not upload audio, and has a model for
"Hey JARVIS". The `openwakeword` package pulls scipy, scikit-learn and tflite-runtime (no wheel for Python 3.12 on
Windows at the time) - too heavy for Light mode and partly not installable.

## Decision
- Re-implement only the inference pipeline (melspectrogram -> embedding -> `hey_jarvis` classifier, 1280-sample
  frames, the same transforms) on `onnxruntime` + `numpy`. The three ONNX files come from the openWakeWord GitHub
  release v0.5.1 and are pinned by SHA-256; a tampered file is refused.
- The browser captures audio (AudioWorklet, echo cancellation, noise suppression), resamples to 16 kHz PCM and
  streams it over `ws://127.0.0.1/api/voice/wake` - same loopback, host, origin, session-cookie and CSRF checks as
  the HTTP API (the HTTP middleware does not cover WebSockets, so the handler checks them itself). One hour per
  stream, refused when muted or when the mode does not allow it.
- Other languages: activation phrases checked on local Whisper text (never a cloud engine).
- Everything is an optional extra (`.[wakeword]`); availability checks use `find_spec`, so Light mode never loads it.

## Consequences
- ~+80 MB and 20-30 ms CPU per second of audio while listening (measured on a 2-vCPU container).
- The model licence is CC BY-NC-SA 4.0: fine for a personal assistant, not for commercial redistribution.
- Verified on synthetic speech only; detection quality with a real voice is a manual check (MAN-21).
