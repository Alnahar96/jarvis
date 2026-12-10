# ADR 0009 — Voice: browser-first, on-device preferred, WAV upload for server engines

Status: accepted (2026-12-10)

## Decision
Push-to-talk only. Default STT is the browser's Web Speech API with `processLocally` (on-device) when supported,
else the vendor cloud service after an explicit disclosure. Optional server engines: local faster-whisper
(CPU, int8) and Gemini (opt-in env flag). The browser converts recordings to 16 kHz mono WAV (accepted by both
server engines). TTS uses `speechSynthesis` with per-language voice choice. Raw audio is never stored.

## Consequences
+ No heavy dependencies by default; privacy-preserving options exist; graceful text fallback.
− Quality depends on the browser/OS voices and language packs; not evaluated with real audio yet.
