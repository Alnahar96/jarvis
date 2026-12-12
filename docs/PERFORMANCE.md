# Performance and light mode (0.5)

## Profiles
`JARVIS_PROFILE=light` (default) is tuned for a Windows laptop with 16 GB RAM, an older 4-core Intel Core i5 and no
graphics card. `standard` gives more headroom. A profile only fills settings you did not set yourself.

| Setting | light | standard |
|---|---|---|
| Background re-indexing of watched folders | every 900 s, 15 s per pass | every 300 s, 30 s per pass |
| Indexing time budget per request | 60 s | 120 s |
| Document parsing worker | 768 MB budget, exits after 60 s idle | 1536 MB budget, exits after 600 s idle |
| Embedding threads (only with `JARVIS_EMBEDDINGS=local`) | 2 | 4 |
| Web sources per research | 4 | 5 |
| Ollama context window / keep loaded | 4096 tokens / 2 min | 8192 tokens / 10 min |

Optional features can be switched off completely (`JARVIS_FEATURE_DESKTOP`, `..._BROWSER`, `..._WEB`, `..._SCREEN`,
`..._VOICE`): their tools are not offered to the model and their libraries are never loaded. Heavy libraries
(document parsers, Pillow, Playwright, the Windows UI Automation stack, fastembed) load on first use only; a test
starts a fresh interpreter and checks that none of them is loaded after startup.

## Measured (Linux build container, 2 vCPU - not the laptop)
`python scripts/measure.py --idle-check` (300 generated txt/md/pdf/docx documents, offline provider):

| | light |
|---|---|
| Start to `/health` | 0.53 s |
| Memory idle / after indexing / after searches | 59 MB / 62 MB / 91 MB |
| Indexing 300 documents | 3.9 s, 0 errors |
| Parsing worker while busy / 60 s later | 98 MB / 0 MB |
| Search median / max | 102 ms / 153 ms |
| Chat round trip (offline) | 63 ms |

Raw numbers: `docs/measurements-light-linux.json`, `docs/measurements-standard-linux.json` (on this machine the
profiles differ little - the differences are in background work, the parsing worker and the local model).

## Measure on the laptop
`scripts\windows_acceptance.py` check **W-16** runs the same measurement with 100 documents and writes the result
into its report; the CI job writes `measurements-windows.json` for a GitHub Windows runner.

## Local AI on a laptop without a graphics card
Ollama runs on the CPU. Use a small model (the setup page suggests `qwen2.5:3b`, `llama3.2:3b` or `gemma3:4b` in light
mode); expect several seconds per answer. Small models follow tool schemas less reliably - every action still goes
through the same permissions and approvals, and the checked outcome tells you what really happened.

## 0.5.1: what the worker's memory budget means
The budget is address space the parsing/validation worker may use **on top of** what the bare interpreter maps at
startup (Linux `RLIMIT_AS`). 0.5.0 capped the total, which includes shared libraries and - on some Linux
distributions - a 220+ MB locale archive, so the usable budget differed per machine. Windows: no cap for this worker.
Format validation of deliverables (0.5.1) runs in the same worker; it parses only files the task itself wrote.

## 0.6.0 measurements (Linux build container, 2 vCPU Xeon @ 2.3 GHz, no GPU; executed 2026-12-11)
Spec §51 asks for separate numbers per component. Real measurements only; nothing below mixes in mocked timings.

| Component | Measured | Notes |
|---|---|---|
| Backend only, Light mode (real process, `measure.py --profile light`) | idle 61.6 MB RSS, startup 0.63 s; 0.5.1: 59.4 MB, 0.53 s | target "below 150 MB" met here; laptop numbers: W-16 |
| Resource sampler | ~0.6 ms per sample, every 15-60 s by mode | |
| Hardware detection | 0.06 s once, cached | |
| Voice: wake word (onnxruntime, 3 models) | +80 MB while listening, model load 176 ms, 20-30 ms CPU per second of audio | only in Hybrid/Power while hands-free waits; onnxruntime stays loaded after first use |
| Voice: eSpeak NG synthesis | 1-3 ms per sentence (0.8-2.6 s of audio) | |
| Voice: browser pipeline (Chrome, fake microphone) | end of speech 900-920 ms (setting 900 ms), first audio 48-56 ms after the reply | recognition was scripted - real Whisper latency not measured here |
| Dashboard / quick window (browser) | not measured separately | runs in your browser's process |
| Browser automation workers | unchanged from 0.5 (Playwright only when used) | |
| Local embeddings, local language models, local Whisper | **not measured** - model downloads blocked here | laptop: `verify_embeddings.py`, MAN-04, MAN-16 |

Light mode imports none of onnxruntime, numpy, pystray, websockets, faster-whisper, Playwright or torch at idle
(checked after using the dashboard); only the `espeakng_loader` path helper is imported.
