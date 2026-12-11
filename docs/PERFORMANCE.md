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
