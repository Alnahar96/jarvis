# Operating modes (0.7.0)

JARVIS has six operating modes. A mode decides **how much of the computer JARVIS uses** and, for Private, **what may
leave the computer**. A mode never changes permissions, approvals, authorized folders or autonomy - those stay
exactly as you set them (tested: `test_v6_modes::test_switching_modes_never_changes_permissions`).

Choose the mode in the top bar of the dashboard, in the quick window (Ctrl+Alt+J) or in the tray menu. The choice
is remembered across restarts. `JARVIS_PROFILE` in `.env` only sets the mode for the very first start
(`standard`, the old 0.5 name, means Hybrid).

| Mode | For | Cloud AI | Background indexing | Parallel tasks | Hands-free / "Hey JARVIS" | Idle memory |
|---|---|---|---|---|---|---|
| **Eco** | battery, weak or busy machines | allowed | off (search still works on what is indexed) | 1 | push-to-talk only | lowest: models unloaded after 30 s |
| **Light** (default) | 8-16 GB laptop, older 4-core CPU, no GPU | allowed | every 15 min, paused under pressure | 1 | hands-free yes, wake word no | low: models unloaded after 2 min |
| **Hybrid** | 16 GB+ and 8+ logical cores on mains power | allowed | every 5 min, paused under pressure | 2 | yes / yes | medium: models kept 10 min |
| **Power** | desktop PC, plenty of RAM (GPU optional) | allowed | every 5 min, never paused | 3 | yes / yes | high: models kept 30 min |
| **Private / offline** | sensitive information | **blocked** | every 15 min, paused under pressure | 1 | hands-free yes, wake word no | low |
| **Auto** | let JARVIS pick Eco/Light/Hybrid/Power | your base privacy setting | as chosen | as chosen | as chosen | as chosen |

## Exact policy values (from `app/modes.py`)

| Setting | Eco | Light | Hybrid | Power | Private |
|---|---|---|---|---|---|
| Resource sampling interval (s) | 60 | 30 | 20 | 15 | 30 |
| Parallel tasks | 1 | 1 | 2 | 3 | 1 |
| Folder watch interval (s; 0 = off) / time per pass (s) | 0 / 10 | 900 / 15 | 300 / 30 | 300 / 60 | 900 / 15 |
| Background indexing | off | pause_on_pressure | pause_on_pressure | on | pause_on_pressure |
| Indexing time budget per request (s) | 30 | 60 | 120 | 240 | 60 |
| Embedding threads | 1 | 2 | 4 | 8 | 2 |
| Document-parsing worker memory cap (MB) / exits when idle after (s) | 512 / 30 | 768 / 60 | 1536 / 600 | 4096 / 900 | 1024 / 60 |
| Web sources per research | 3 | 4 | 5 | 6 | 4 (web is blocked) |
| Unload idle speech/embedding models after (s) | 30 | 120 | 600 | 1800 | 300 |
| Ollama context / keep-alive | 2048 / 0 | 4096 / 2m | 8192 / 10m | 16384 / 30m | 4096 / 5m |
| Hands-free voice / wake word | no / no | yes / no | yes / yes | yes / yes | yes / no |
| Screen watch (owner-started) | allowed | allowed | allowed | allowed | allowed |
| Pressure thresholds RAM % / CPU % / battery % | 80 / 80 / 30 | 85 / 90 / 20 | 85 / 90 / 20 | 90 / 95 / 20 | 85 / 90 / 20 |
| `gpu`, `local_models` (recorded, see below) | off, none | off, optional | auto, preferred | auto, preferred | auto, required |

**Honest note on GPU and local models.** In 0.6.0 the `gpu`, `local_models` and `vram_budget_mb` values are shown
and stored, but they do **not** switch JARVIS's own models (local Whisper, the embedding model) to a GPU - those run
on the CPU. A GPU is only ever reported as *usable* after a library has actually enumerated it (never assumed); Ollama
decides its own GPU use. GPU acceleration for JARVIS's own models needs a machine with a GPU to test on, so it is
deferred rather than claimed.

## What "pressure" does (resource manager)
The resource manager samples CPU, RAM, swap and battery at the mode's interval (a cheap sample: about 0.6 ms
measured here). Levels: **normal**, **elevated** (one threshold exceeded), **critical** (RAM nearly full, or low
battery while not charging). Under elevated/critical pressure JARVIS:
- pauses the folder watcher if the mode says `pause_on_pressure` (Power keeps it running);
- lets only one task run at a time; a further request waits up to 30 s (`JARVIS_QUEUE_WAIT_S`), then is refused with
  "busy" - it is never started half-way;
- at critical: asks a local Ollama to unload its model at once (JARVIS's own speech and embedding models are
  unloaded by the mode's idle timer in every state - 30 s in Eco up to 30 min in Power);
- shows a notice in the top bar.

A running task is **never interrupted** by pressure (tested); only new work is limited. When pressure ends,
background work resumes.

## Auto mode
Auto picks Eco, Light, Hybrid or Power from what the hardware has and is doing, and says why (System dialog):
battery saver or low battery or < 7.5 GB RAM -> Eco; a tested GPU + 15 GB RAM on mains -> Power; 15 GB + 8 logical
cores on mains -> Hybrid; otherwise Light; CPU above 85 % -> one step lighter. It re-evaluates at the sampling
interval but changes at most every 5 minutes (no flapping).

Auto **never** enters or leaves Private, and never relaxes privacy: it always keeps your *base privacy* setting.

## Private / offline mode
Everything that could send data off the computer is checked **at the moment of the call** (not only when the mode
is selected): cloud AI providers, web search, page fetches, the controlled browser, downloads, cloud speech
recognition, cloud screenshot analysis, model downloads and network checks. In Private mode:
- the AI tools that would go online are not even offered to the model; if a call slips through it is refused with
  `blocked_by_private_mode` and audited (kind only, never the URL);
- a task that was running when you switched to Private pauses with the reason "private mode" instead of switching
  to another provider; JARVIS never silently falls back to a cloud model;
- local models only: Ollama on this computer (or hosts you list in `JARVIS_PRIVATE_ALLOWED_HOSTS`), local Whisper
  and local embeddings load from local files only;
- "Hey JARVIS" is off (Private follows Light's voice policy); push-to-talk with local Whisper works.

Verified here with a socket-level monitor: while a private document is indexed, searched and summarized, and the
(scripted) model tries every outbound tool, **no connection to anything other than 127.0.0.1 is attempted**
(`test_v6_private::test_private_workflow_sends_nothing_off_the_computer`).

**0.7.0 additions to Private mode:** connected services (Gmail, Microsoft 365, GitHub, REST APIs, webhooks, SAP,
Power Platform) are refused before you are even asked - except services on this computer such as a local n8n;
MCP servers and plugins are not started and running ones are stopped (a local server may run only inside a network
sandbox, which exists on Linux but not on Windows); workflow tasks that would need the network fail with the same
reason. Both switches (`integrations`, `external_processes`) can also be turned off on their own in custom profiles.
Verified by `test_v7_security::test_private_mode_blocks_integrations_mcp_and_workflows_together`.

**Concurrency (0.7.0):** connector calls and parallel workflow tasks may run up to twice the mode's task limit
(they mostly wait on the network) and only one at a time under resource pressure; the number of running MCP servers
follows the same limit, idle servers stop after the mode's idle-unload time.

Not covered (documented in the System dialog): programs you start yourself, the browser you use to view the
dashboard, Windows itself. Entering and leaving Private is the owner's decision only - Auto cannot do it.

## Base privacy (all modes except Private)
In the System dialog you can switch off individual kinds of outbound data for all other modes: cloud AI, web and
browser, cloud speech recognition, screenshots to a cloud model, model downloads, reachability checks. Auto keeps
these settings.

## Custom profiles
System -> Custom profiles: start from a built-in mode and change any of the values above within safe limits (for
example parallel tasks 1-8, worker memory 128 MB - 32 GB). Up to 20 profiles. They cannot change permissions.

## Settings you write yourself win
A value you put in `.env` yourself (for example `JARVIS_WATCH_INTERVAL_S=0`) always wins over every mode; the System
dialog lists such keys under "Set explicitly in .env".

## Measured cost (Linux build container, 2 vCPU; your laptop: `scripts\windows_acceptance.py` W-16, W-22)
| | Light | with "Hey JARVIS" listening (Hybrid/Power) |
|---|---|---|
| Server memory idle | 61.6 MB (0.5.1: 59.4 MB) | about +80 MB while listening (onnxruntime + 3 small models); onnxruntime stays loaded after first use |
| CPU | ~0 % idle | about 2-3 % of one core (20-30 ms per second of audio) |
| Startup | 0.63 s (0.5.1: 0.53 s) | detector loads in ~0.2 s when listening starts |

Light mode loads none of the optional voice/desktop libraries (checked: after using the dashboard, only the tiny
`espeakng_loader` path helper is imported).
