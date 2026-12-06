"""Prices for one API or MCP call.

The Telegram bot still charges PRICE_USD for a whole reply. These amounts
are the per-call prices for agents. They are USDC atomic units (6 decimals).
"""

from __future__ import annotations

import os
from decimal import Decimal, ROUND_HALF_UP

_DEFAULTS = {
    "cite": "0.01",
    "search": "0.01",
    "match": "0.05",
    "trip": "0.01",
    "compare": "0.02",
}

_ENV = {
    "cite": "PRICE_CITE_USD",
    "search": "PRICE_SEARCH_USD",
    "match": "PRICE_MATCH_USD",
    "trip": "PRICE_TRIP_USD",
    "compare": "PRICE_COMPARE_USD",
}


def quote_usd(kind: str) -> Decimal:
    if kind not in _DEFAULTS:
        raise KeyError(kind)
    raw = os.environ.get(_ENV[kind], "").strip() or _DEFAULTS[kind]
    return Decimal(raw)


def quote_micro(kind: str) -> int:
    """USDC atomic units for one successful call of this kind.

    Search previews are free. PRICE_SEARCH_USD is not applied.
    """
    if kind == "search":
        return 0
    amount = (quote_usd(kind) * Decimal(1_000_000)).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    return int(amount)


def free_tier_calls() -> int:
    raw = os.environ.get("FREE_TIER_CALLS", "").strip() or "10"
    return max(0, int(raw))


def rate_limit_per_minute() -> int:
    raw = os.environ.get("RATE_LIMIT_PER_MINUTE", "").strip() or "60"
    return max(1, int(raw))


def format_usd(micro: int) -> str:
    return f"{Decimal(micro) / Decimal(1_000_000):.2f}"
