"""Rate limiting, daily budgets and usage/cost tracking.

- RateLimiter: all chat/approval/voice requests (in-process sliding window).
- DailyBudget: blocks NEW external provider calls when the daily request, token or cost limit is reached.
- UsageTracker: records every external call (tokens + estimated cost) for the usage dashboard.
Costs are local estimates from list prices, not bills; use provider billing caps as well.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Callable
from datetime import timedelta
from typing import Any
from zoneinfo import ZoneInfo

from .config import Settings
from .db import Database
from .providers import pricing
from .util import Clock, iso


class RateLimitExceeded(Exception):
    pass


class BudgetExceeded(Exception):
    def __init__(self, code: str = "budget_exhausted") -> None:
        super().__init__(code)
        self.code = code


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
    """Counts external requests/tokens/cost per local day and blocks new external calls once exhausted."""

    def __init__(self, db: Database, settings: Settings, clock: Clock) -> None:
        self._db = db
        self._settings = settings
        self._clock = clock

    def day(self) -> str:
        return self._clock().astimezone(ZoneInfo(self._settings.timezone)).date().isoformat()

    def reserve(self, *, billable: bool = False) -> None:
        """Atomically count one external request, or raise if a daily limit is reached."""
        day = self.day()
        with self._db.transaction() as conn:
            conn.execute("INSERT OR IGNORE INTO usage_daily (day) VALUES (?)", (day,))
            row = conn.execute(
                "SELECT requests, input_tokens + output_tokens AS tokens, billed_cost_usd"
                " FROM usage_daily WHERE day = ?",
                (day,),
            ).fetchone()
            if (
                row["requests"] >= self._settings.daily_request_budget
                or row["tokens"] >= self._settings.daily_token_budget
            ):
                raise BudgetExceeded("budget_exhausted")
            if billable:
                if not self._settings.allow_paid_usage:
                    raise BudgetExceeded("paid_usage_disabled")
                if row["billed_cost_usd"] >= self._settings.daily_cost_limit_usd:
                    raise BudgetExceeded("cost_limit_reached")
            conn.execute("UPDATE usage_daily SET requests = requests + 1 WHERE day = ?", (day,))

    def record_tokens(self, input_tokens: int, output_tokens: int, billed_cost_usd: float = 0.0) -> None:
        day = self.day()
        with self._db.transaction() as conn:
            conn.execute("INSERT OR IGNORE INTO usage_daily (day) VALUES (?)", (day,))
            conn.execute(
                "UPDATE usage_daily SET input_tokens = input_tokens + ?, output_tokens = output_tokens + ?,"
                " billed_cost_usd = billed_cost_usd + ? WHERE day = ?",
                (max(0, int(input_tokens)), max(0, int(output_tokens)), max(0.0, float(billed_cost_usd)), day),
            )

    def usage_today(self) -> dict[str, Any]:
        day = self.day()
        with self._db.read() as conn:
            row = conn.execute(
                "SELECT day, requests, input_tokens, output_tokens FROM usage_daily WHERE day = ?", (day,)
            ).fetchone()
        if row is None:
            return {"day": day, "requests": 0, "input_tokens": 0, "output_tokens": 0}
        return dict(row)


class UsageTracker:
    def __init__(self, db: Database, settings: Settings, budget: DailyBudget, clock: Clock) -> None:
        self._db = db
        self._settings = settings
        self._budget = budget
        self._clock = clock

    def record(self, *, provider: str, model: str | None, purpose: str, input_tokens: int, output_tokens: int,
               billable: bool, request_id: str | None, audio_input_tokens: int = 0) -> pricing.CostEstimate:
        cost = pricing.estimate(model, input_tokens, output_tokens, billable=billable,
                                audio_input_tokens=audio_input_tokens)
        with self._db.transaction() as conn:
            conn.execute(
                "INSERT INTO usage_events (timestamp, day, request_id, provider, model, purpose, input_tokens,"
                " output_tokens, list_cost_usd, billed_cost_usd, billable) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (iso(self._clock()), self._budget.day(), request_id, provider, model, purpose,
                 int(input_tokens), int(output_tokens), cost.list_price_usd, cost.billed_usd, 1 if billable else 0),
            )
        # Unknown price on a billable provider counts as "unknown" - the daily cost limit cannot see it,
        # which is why billable providers also need provider-side billing caps.
        self._budget.record_tokens(input_tokens, output_tokens, cost.billed_usd or 0.0)
        return cost

    def dashboard(self, days: int = 7) -> dict[str, Any]:
        today = self._budget.day()
        start = (self._clock() - timedelta(days=days - 1)).astimezone(ZoneInfo(self._settings.timezone)).date().isoformat()
        with self._db.read() as conn:
            rows = conn.execute(
                "SELECT day, provider, model, purpose, COUNT(*) AS calls, SUM(input_tokens) AS input_tokens,"
                " SUM(output_tokens) AS output_tokens, SUM(list_cost_usd) AS list_cost_usd,"
                " SUM(billed_cost_usd) AS billed_cost_usd, MAX(billable) AS billable,"
                " SUM(CASE WHEN list_cost_usd IS NULL THEN 1 ELSE 0 END) AS unpriced_calls"
                " FROM usage_events WHERE day >= ? GROUP BY day, provider, model, purpose ORDER BY day DESC",
                (start,),
            ).fetchall()
            daily = conn.execute(
                "SELECT requests, input_tokens, output_tokens, billed_cost_usd FROM usage_daily WHERE day = ?",
                (today,),
            ).fetchone()
        today_counts = dict(daily) if daily else {"requests": 0, "input_tokens": 0, "output_tokens": 0,
                                                  "billed_cost_usd": 0.0}
        s = self._settings
        return {
            "day": today,
            "today": today_counts,
            "limits": {
                "daily_request_budget": s.daily_request_budget,
                "daily_token_budget": s.daily_token_budget,
                "daily_cost_limit_usd": s.daily_cost_limit_usd,
                "allow_paid_usage": s.allow_paid_usage,
                "rate_limit_per_minute": s.rate_limit_per_minute,
                "max_output_tokens": s.max_output_tokens,
            },
            "remaining": {
                "requests": max(0, s.daily_request_budget - today_counts["requests"]),
                "tokens": max(0, s.daily_token_budget - today_counts["input_tokens"] - today_counts["output_tokens"]),
            },
            "breakdown": [dict(r) for r in rows],
            "pricing_checked_on": pricing.CHECKED_ON,
            "note": "Estimates from list prices; free-tier usage is billed 0. Not a bill.",
        }
