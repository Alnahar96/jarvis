"""List prices for cost ESTIMATES (USD per 1M tokens, standard tier, text).

Sources (checked 2026-12-10, from stored copies of the official pages):
- Gemini: https://ai.google.dev/gemini-api/docs/pricing
- OpenAI: https://developers.openai.com/api/docs/models/<model>
Prices change. Override or extend with JARVIS_PRICE_OVERRIDES='{"model": [input, output]}'.
Estimates are not bills: free-tier Gemini usage is reported as billed=0 with a list-price equivalent.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass

CHECKED_ON = "2026-12-10"

# model -> (input per 1M, output per 1M, audio input per 1M or None)
PRICES: dict[str, tuple[float, float, float | None]] = {
    "gemini-3.5-flash": (1.50, 9.00, None),
    "gemini-3.1-flash-lite": (0.25, 1.50, 0.50),
    "gemini-2.5-flash": (0.30, 2.50, 1.00),
    "gemini-2.5-flash-lite": (0.10, 0.40, 0.30),
    "gemini-embedding-001": (0.15, 0.0, None),
    "gpt-5.4-mini": (0.75, 4.50, None),
    "gpt-5-nano": (0.05, 0.40, None),
}


@dataclass(frozen=True)
class CostEstimate:
    list_price_usd: float | None  # what this usage would cost at paid list prices (None = unknown model)
    billed_usd: float | None  # expected charge: 0 on a free tier, list price when billable, None if unknown


def _prices(model: str) -> tuple[float, float, float | None] | None:
    raw = os.environ.get("JARVIS_PRICE_OVERRIDES")
    if raw:
        try:
            overrides = json.loads(raw)
            if model in overrides:
                values = overrides[model]
                return float(values[0]), float(values[1]), (float(values[2]) if len(values) > 2 else None)
        except (ValueError, TypeError, IndexError, KeyError):
            pass
    return PRICES.get(model)


def estimate(model: str | None, input_tokens: int, output_tokens: int, *, billable: bool,
             audio_input_tokens: int = 0) -> CostEstimate:
    prices = _prices(model) if model else None
    if prices is None:
        return CostEstimate(None, 0.0 if not billable else None)
    in_price, out_price, audio_price = prices
    text_in = max(0, input_tokens - audio_input_tokens)
    cost = (text_in * in_price + output_tokens * out_price
            + audio_input_tokens * (audio_price if audio_price is not None else in_price)) / 1_000_000
    cost = round(cost, 6)
    return CostEstimate(cost, cost if billable else 0.0)
