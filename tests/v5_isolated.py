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
