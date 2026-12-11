"""Child process for hard-cancellable work (0.5): `python -m app.isolated_worker <memory_mb> <idle_s>`.

Protocol: one JSON object per line on stdin {"target": "module:function", "args": [...], "kwargs": {...}};
one JSON line per reply on stdout {"ok": value} or {"error": [type, message]}. JSON, not pickle: if a hostile
document compromised this process, its replies still could not execute code in JARVIS.
"""

from __future__ import annotations

import importlib
import json
import os
import select
import sys
import threading


def _limit_memory(memory_mb: int) -> None:
    if memory_mb and os.name == "posix":
        try:
            import resource

            limit = memory_mb * 1024 * 1024
            resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
        except (ImportError, ValueError, OSError):
            pass


def _readline_with_idle(idle_s: float) -> str | None:
    """A line from stdin, or None when idle for idle_s seconds (works on Windows pipes too)."""
    if idle_s <= 0:
        return sys.stdin.readline()
    if os.name == "posix":
        ready, _, _ = select.select([sys.stdin], [], [], idle_s)
        return sys.stdin.readline() if ready else None
    box: list[str] = []
    reader = threading.Thread(target=lambda: box.append(sys.stdin.readline()), daemon=True)
    reader.start()
    reader.join(idle_s)
    return box[0] if box else None


def main() -> int:
    memory_mb = int(sys.argv[1]) if len(sys.argv) > 1 else 0
    idle_s = float(sys.argv[2]) if len(sys.argv) > 2 else 0.0
    _limit_memory(memory_mb)
    out = sys.stdout
    sys.stdout = sys.stderr  # stray prints of libraries never corrupt the reply channel
    while True:
        line = _readline_with_idle(idle_s)
        if line is None or line == "":
            return 0  # idle or the parent closed the pipe
        try:
            message = json.loads(line)
            module, _, name = str(message["target"]).partition(":")
            if not module.startswith(("app.", "tests.")):
                raise PermissionError("target not allowed")
            fn = getattr(importlib.import_module(module), name)
            reply = {"ok": fn(*message.get("args", []), **message.get("kwargs", {}))}
        except BaseException as exc:  # noqa: BLE001 - reported to the parent
            code = getattr(exc, "code", None)
            reply = {"error": [type(exc).__name__, str(code or exc)[:300]]}
        try:
            out.write(json.dumps(reply, ensure_ascii=False, default=str) + "\n")
            out.flush()
        except (OSError, ValueError):
            return 0


if __name__ == "__main__":
    raise SystemExit(main())
