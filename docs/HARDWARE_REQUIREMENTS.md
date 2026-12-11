# Hardware requirements and detection (0.6.0)

## Minimum and recommended

| | Minimum (Light / Eco) | Comfortable (Hybrid) | Desktop (Power) |
|---|---|---|---|
| OS | Windows 10/11 64-bit | same | same |
| CPU | 4 cores (an older Core i5 is fine) | 8 logical cores | 8+ cores |
| RAM | 8 GB (16 GB recommended) | 16 GB | 32 GB |
| GPU | none needed | none needed | optional (used by Ollama; JARVIS's own models stay on the CPU in 0.6.0) |
| Disk | ~0.5 GB for the Python environment (the dev environment here: 495 MB incl. test tools) + Python itself; optional: multilingual search model, local Whisper (~150 MB for `base`), wake-word models (~3 MB) | | |
| Network | for cloud AI and web research; none in Private mode | | |
| Microphone / speakers | optional (voice) | | |

The **owner's laptop** (16 GB RAM, older Intel Core i5, no GPU) is the reference machine: Light is the default
mode, and every 0.6 feature that costs memory or CPU is optional and off in Light (see OPERATING_MODES.md).

## What JARVIS uses (measured)
Linux build container, 2 vCPU (Xeon @ 2.3 GHz), Python 3.12 - your laptop's numbers come from
`scripts\windows_acceptance.py` (W-16 Light mode, W-22 wake word) and from the Windows CI job:

| Item | Value |
|---|---|
| Server memory idle, Light | 61.6 MB |
| Startup | 0.63 s |
| Index 300 documents (txt/md/pdf/docx), Light | 3.9 s |
| Search (median) | 93.5 ms |
| Document-parsing worker (separate process, exits when idle) | 97.5 MB |
| Hardware detection (once, cached) | 0.06 s |
| Resource sample (every 15-60 s by mode) | ~0.6 ms |
| "Hey JARVIS" while listening (Hybrid/Power) | +80 MB, 20-30 ms CPU per second of audio |
| Offline speech output (eSpeak NG) | ~1-3 ms per sentence |
| Local Whisper (optional) | not measured here (model download blocked); unloaded after the mode's idle time |

## Hardware detection
System -> Hardware shows every item with **where it came from** and **how certain** it is: `detected`,
`not_detected`, `unavailable` (the probe could not run) or `error` - nothing is guessed.

| Item | Windows source | Other platforms |
|---|---|---|
| CPU model, cores | registry (`HARDWARE\DESCRIPTION\System\CentralProcessor\0`), psutil | /proc/cpuinfo, psutil |
| Memory, swap | psutil | psutil |
| GPUs, dedicated memory | registry display adapters; `nvidia-smi` if present | `nvidia-smi`, /sys/class/drm |
| CUDA | **usable only if a library actually enumerated a device** (ctranslate2); a driver alone counts as "driver only" | same |
| Local AI backends | installed packages; Ollama asked on 127.0.0.1 only (models, GPU in use) | same |
| Storage | free/total of the data folder's volume | same |
| Power | battery, charging, battery saver (`GetSystemPowerStatus`), power plan (`powercfg`) | psutil battery |
| Displays | `EnumDisplayMonitors` + `GetDpiForMonitor` (position, size, DPI) | `xrandr` |
| Audio devices, screen | reported by the browser (counts and names only after you allowed the microphone) | same |

Status on Windows: **the Windows probes are implemented but have not yet run on Windows** (no Windows machine in
the build environment). W-17 and W-18 in `scripts\windows_acceptance.py` and the Windows CI job are their first real
runs; compare the numbers with Task Manager.

## Moving to a stronger PC later
Copy the JARVIS folder (or install fresh and copy `data\` and `.env`), run `install.ps1`, then choose Hybrid or Power
in the top bar - or Auto, which picks from the detected hardware. GPU acceleration for JARVIS's own models is not
part of 0.6.0; Ollama uses a GPU on its own.
