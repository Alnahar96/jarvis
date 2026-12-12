# ADR 0025 - Tray, hotkeys and quick window inside the server process, on the same code paths (0.6.0)

## Status
Accepted (0.6.0).

## Context
The specification asks for a native Windows experience: tray icon, global hotkey, quick popup. A separate tray
process would need its own authentication to the local API; a second implementation of mode switching, mute and
STOP would risk diverging from the audited dashboard paths.

## Decision
- The tray (`pystray`, optional) and the hotkeys (`RegisterHotKey` via ctypes, no package) run as threads in the
  server process and call the same functions as the dashboard: the mode manager, the voice mute and one shared
  `emergency_stop_all` (which also ends a screen watch). Every action is audited as before, with its source.
- Hotkeys another program owns are reported as "taken"; JARVIS never unregisters or overrides them.
- The quick window is an ordinary page (`/quick`) with the same session and CSRF protection, opened as a small
  Edge/Chrome app window when available. Approvals stay in the full window.
- The menu is a pure data model (`build_menu`) so it can be tested without a desktop; the pystray conversion is
  tested with pystray's dummy backend.

## Consequences
- If the server process hangs, the tray hangs with it; the existing out-of-process STOP overlay (0.3) remains the
  independent stop during desktop automation.
- Windows behaviour (notification area, hotkey registration in a real session) is verified only by W-20/W-21 and
  MAN-28.
