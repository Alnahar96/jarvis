"""Rate limiting (all chat/approval requests) and daily budget (external provider calls only)."""

from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Callable
from zoneinfo import ZoneInfo

from .config import Settings
from .db import Database
from .util import Clock


class RateLimitExceeded(Exception):
    pass


class BudgetExceeded(Exception):
    pass


class RateLimiter:
    """In-process sliding window. Single-user, single-process app: no shared store needed."""

    def __init__(self, per_minute: int, monotonic: Callable[[], float] = time.monotonic) -> None:
        self._limit = per_minute
        self._monotonic = monotonic
        self._events: deque[float] = deque()
        self._lock = threading.Lock()

    def check(self) -> None:
        now = self._monotonic()
        with self._lock:
            while self._events and now - self._events[0] >= 60.0:
                self._events.popleft()
            if len(self._events) >= self._limit:
                raise RateLimitExceeded()
            self._events.append(now)


class DailyBudget:
    """Counts requests/tokens per local day. Blocks new external calls once exhausted.

    These are local estimates, not provider bills; use provider billing caps as well.
    """

    def __init__(self, db: Database, settings: Settings, clock: Clock) -> None:
        self._db = db
        self._settings = settings
        self._clock = clock

    def _day(self) -> str:
        return self._clock().astimezone(ZoneInfo(self._settings.timezone)).date().isoformat()

    def reserve(self) -> None:
        """Atomically count one external request, or raise if the budget is exhausted."""
        day = self._day()
        with self._db.transaction() as conn:
            conn.execute("INSERT OR IGNORE INTO usage_daily (day) VALUES (?)", (day,))
            row = conn.execute(
                "SELECT requests, input_tokens + output_tokens AS tokens FROM usage_daily WHERE day = ?",
                (day,),
            ).fetchone()
            if (
                row["requests"] >= self._settings.daily_request_budget
                or row["tokens"] >= self._settings.daily_token_budget
            ):
                raise BudgetExceeded()
            conn.execute("UPDATE usage_daily SET requests = requests + 1 WHERE day = ?", (day,))

    def record_tokens(self, input_tokens: int, output_tokens: int) -> None:
        day = self._day()
        with self._db.transaction() as conn:
            conn.execute("INSERT OR IGNORE INTO usage_daily (day) VALUES (?)", (day,))
            conn.execute(
                "UPDATE usage_daily SET input_tokens = input_tokens + ?, output_tokens = output_tokens + ?"
                " WHERE day = ?",
                (max(0, int(input_tokens)), max(0, int(output_tokens)), day),
            )

    def usage_today(self) -> dict[str, int | str]:
        day = self._day()
        with self._db.read() as conn:
            row = conn.execute("SELECT * FROM usage_daily WHERE day = ?", (day,)).fetchone()
        if row is None:
            return {"day": day, "requests": 0, "input_tokens": 0, "output_tokens": 0}
        return dict(row)
