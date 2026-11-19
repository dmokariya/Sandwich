"""The frozen instrument universe register.

One source of truth for every module that must agree on which underlyings are
authorised. The register mirrors Constitution Annex A (amendment `1.3.0`):

* option underlyings — the verified-chain register, currently BTC and ETH;
* perpetual hedge underlyings — BTC, ETH, SOL and XRP, permitted only as a
  synthetic delta hedge or as reference pricing.

Nothing here may be mutated at runtime. A new underlying requires an owner
amendment to Annex A, a schema migration and a new hash pin.
"""
from __future__ import annotations

from typing import Optional

# Verified European option chains (Annex A.1).
OPTION_UNDERLYINGS = ("BTC", "ETH")

# Perpetuals admitted as hedges or reference pricing (Annex A.2).
HEDGE_UNDERLYINGS = ("BTC", "ETH", "SOL", "XRP")

# Every authorised underlying.
UNDERLYINGS = frozenset(HEDGE_UNDERLYINGS)

# Venue perpetual symbol per underlying.
PERPETUAL_SYMBOLS = {
    "BTC": "BTCUSD",
    "ETH": "ETHUSD",
    "SOL": "SOLUSD",
    "XRP": "XRPUSD",
}

# Option chains exist only where the venue lists them.
OPTION_UNDERLYING_SET = frozenset(OPTION_UNDERLYINGS)


def normalize_underlying(value: object) -> Optional[str]:
    """Return the exact register token, or ``None``.

    Matching is exact. Prefix matching is forbidden: the venue lists
    ``ETHFIUSD`` and a prefix rule would silently file it as ``ETH``.
    """
    text = str(value or "").strip().upper()
    if text in UNDERLYINGS:
        return text
    return None


def perpetual_symbol(underlying: str) -> Optional[str]:
    """Return the venue perpetual symbol for an authorised underlying."""
    return PERPETUAL_SYMBOLS.get(str(underlying or "").strip().upper())


__all__ = [
    "OPTION_UNDERLYINGS", "HEDGE_UNDERLYINGS", "UNDERLYINGS",
    "PERPETUAL_SYMBOLS", "OPTION_UNDERLYING_SET", "normalize_underlying",
    "perpetual_symbol",
]
