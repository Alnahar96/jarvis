# ADR 0023 - Operating modes as resource + privacy policies; one egress gate checked at call time (0.6.0)

## Status
Accepted (0.6.0). Extends ADR 0021 (light profile and optional features).

## Context
The specification asks for six modes (Eco, Light, Hybrid, Power, Private, Auto), switchable at runtime, with custom
profiles, and requires that automatic mode changes never weaken privacy or security and that Private mode never
silently uses the cloud. 0.5 had two static profiles applied at startup.

## Decision
- A mode = a `ResourcePolicy` (limits, intervals, voice/screen allowances) + a `PrivacyPolicy` (which kinds of data
  may leave the computer). Applying a mode changes only those settings; permissions, scopes, approvals and folders
  are outside the mode manager's reach (it holds no reference to them).
- Values the owner wrote in `.env` are recorded at startup and never overwritten by a mode.
- Auto chooses only among Eco/Light/Hybrid/Power from detected hardware and load, with a 5-minute dwell time, and
  always keeps the owner's base privacy policy. Entering or leaving Private is an owner action only.
- One `EgressGuard` holds the current privacy policy. Every outbound path asks it **at the moment of the call**:
  providers through a proxy around network methods, fetch/search/browser/download, cloud speech, cloud vision,
  model downloads, network checks. Tools that cannot run are hidden from the model and refused before any approval.
  A run that hits the gate pauses with reason `private_mode`; there is no fallback to another provider.

## Consequences
- Switching modes mid-task is safe: a task already using the cloud stops at its next call.
- The guard covers JARVIS's own code paths only; other programs and the browser showing the dashboard are outside it
  (stated in the System dialog). Verified with a socket-level monitor in tests, not with an OS firewall.
- `gpu`, `local_models` and `vram_budget_mb` are recorded but not yet enforced (no GPU to test GPU execution).
