"""Functions executed inside the isolated worker process by the 0.5 cancellation tests (imported by path)."""

from __future__ import annotations

import time
from pathlib import Path


def sleep_then_write(path: str, delay: float) -> str:
    """Non-cooperative: ignores every cancellation signal, then mutates a file."""
    time.sleep(delay)
    Path(path).write_text("written after the delay", encoding="utf-8")
    return "written"


def hog(megabytes: int) -> int:
    block = bytearray(megabytes * 1024 * 1024)
    return len(block)


def echo(value: object) -> object:
    return value


def exhaust_then_import(module: str, keep_free_kb: int = 384) -> str:
    """Use up the worker's address-space budget, leave a small gap, then import a C extension module that is not
    loaded yet. Under RLIMIT_AS the shared library cannot be mapped: Linux reports this as ImportError('... failed
    to map segment from shared object'), not MemoryError - the 0.5.1 memory-cap finding."""
    import importlib

    hoard: list[bytearray] = []
    size = 16 * 1024 * 1024
    while size >= 64 * 1024:
        try:
            hoard.append(bytearray(size))
        except MemoryError:
            size //= 2
    freed = 0
    while hoard and freed < keep_free_kb * 1024:  # a small gap: enough for Python objects, not for the library
        freed += len(hoard.pop())
    importlib.import_module(module)
    return f"imported {module} with {len(hoard)} blocks held"
