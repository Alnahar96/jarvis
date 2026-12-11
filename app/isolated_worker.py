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


def _address_space_now() -> int | None:
    """Current virtual address-space size of this process (Linux), in bytes."""
    try:
        with open("/proc/self/status", encoding="ascii") as fh:
            for line in fh:
                if line.startswith("VmSize:"):
                    return int(line.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        return None
    return None


def _limit_memory(memory_mb: int) -> int | None:
    """Cap the address space at (what the interpreter already maps) + memory_mb (0.5.1).

    RLIMIT_AS counts every mapping, also those unrelated to the work: shared libraries, the locale archive that glibc
    maps at startup (220+ MB on Fedora/RHEL with all language packs), allocator reservations. An absolute cap
    therefore left a different budget on every machine - sometimes almost none. The budget is now the same
    everywhere: memory_mb on top of the bare interpreter. Returns the limit in bytes (None = no cap)."""
    if not memory_mb or os.name != "posix":
        return None
    try:
        import resource

        baseline = _address_space_now() or 0
        limit = baseline + memory_mb * 1024 * 1024
        _soft, hard = resource.getrlimit(resource.RLIMIT_AS)
        if hard != resource.RLIM_INFINITY and hard < limit:
            limit = hard  # an existing, lower limit of the environment stays in force
        resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
        return limit
    except (ImportError, ValueError, OSError):
        return None


# What exhausting the address space looks like besides MemoryError: a shared library (C extension imported by the
# work) cannot be mapped -> ImportError("...: failed to map segment from shared object"); mmap/thread creation
# fails with ENOMEM -> OSError / RuntimeError("can't start new thread").
_EXHAUSTION_TEXT = ("failed to map segment", "cannot allocate memory", "can't start new thread",
                    "cannot map zero-fill pages")


def _memory_exhausted(exc: BaseException, capped: bool) -> bool:
    if isinstance(exc, MemoryError):
        return True
    if not capped:
        return False  # without a cap, an ImportError is an ImportError
    if isinstance(exc, OSError) and exc.errno == 12:  # ENOMEM
        return True
    if isinstance(exc, (ImportError, OSError, RuntimeError)):
        text = str(exc).lower()
        return any(mark in text for mark in _EXHAUSTION_TEXT)
    return False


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
    capped = _limit_memory(memory_mb) is not None
    out = sys.stdout
    sys.stdout = sys.stderr  # stray prints of libraries never corrupt the reply channel
    # Prebuilt, so it can still be sent when building a reply fails for lack of memory.
    out_of_memory = json.dumps({"error": ["MemoryError", "while reporting the error"]}) + "\n"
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
            try:
                if _memory_exhausted(exc, capped):
                    # one category, whatever the exception type; the original is kept for diagnosis
                    reply = {"error": ["MemoryError", f"{type(exc).__name__}: {exc}"[:300]]}
                else:
                    code = getattr(exc, "code", None)
                    reply = {"error": [type(exc).__name__, str(code or exc)[:300]]}
            except MemoryError:
                reply = None
        try:
            out.write(json.dumps(reply, ensure_ascii=False, default=str) + "\n" if reply is not None
                      else out_of_memory)
            out.flush()
        except MemoryError:
            out.write(out_of_memory)
            out.flush()
        except (OSError, ValueError):
            return 0


if __name__ == "__main__":
    raise SystemExit(main())
