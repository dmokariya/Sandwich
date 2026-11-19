"""Venue identities and symbol routing.

A venue-qualified symbol is ``EXCHANGE:VENUE_SYMBOL``. Legacy Delta symbols
without a colon continue to work so existing databases and tests remain valid.
The module is intentionally pure; adapters own transport and normalization.
"""
from __future__ import annotations

from typing import Optional, Tuple

DELTA = "DELTA_INDIA"
BINANCE_SPOT = "BINANCE_SPOT"
BINANCE_FUTURES = "BINANCE_FUTURES"
EXCHANGES = (DELTA, BINANCE_SPOT, BINANCE_FUTURES)
EXPECTED_CLASS = {
    DELTA: None,
    BINANCE_SPOT: "SPOT",
    BINANCE_FUTURES: None,
}
QUOTE_SUFFIXES = ("USDT", "USDC", "FDUSD", "USD", "INR")

# Initial liquid watchlist. Discovery still scans every public product; these
# are the symbols whose five-minute rings are hydrated and evaluated. A richer
# watchlist is a configuration amendment, never a hard-coded trade universe.


def full_symbol(exchange: str, symbol: str) -> str:
    return "{0}:{1}".format(exchange, symbol)


BINANCE_ASSETS = ("BTC", "ETH", "BNB", "SOL", "XRP", "DOGE", "ADA", "AVAX",
                  "LINK", "DOT")
BINANCE_SPOT_WATCHLIST = tuple(
    full_symbol(BINANCE_SPOT, asset + "USDT") for asset in BINANCE_ASSETS)
BINANCE_FUTURES_WATCHLIST = tuple(
    full_symbol(BINANCE_FUTURES, asset + "USDT") for asset in BINANCE_ASSETS)
DELTA_SPOT_WATCHLIST = ("BTC_INR", "ETH_INR", "SOL_INR", "XRP_INR")


def exchange_for(symbol: str) -> str:
    text = str(symbol or "")
    if ":" in text:
        return text.split(":", 1)[0].upper()
    return DELTA


def venue_symbol(symbol: str) -> str:
    text = str(symbol or "")
    return text.split(":", 1)[1] if ":" in text else text


def underlying_for(symbol: str, instrument_row: Optional[str] = None) -> Optional[str]:
    """Return the base asset, preferring an explicit instrument row."""
    if instrument_row:
        return str(instrument_row).upper()
    text = venue_symbol(symbol).upper()
    if text.startswith(("C-", "P-")):
        parts = text.split("-")
        return parts[1] if len(parts) > 1 else None
    if text.endswith("_INR"):
        return text[:-4]
    for suffix in QUOTE_SUFFIXES:
        if text.endswith(suffix) and len(text) > len(suffix):
            return text[:-len(suffix)]
    return None


def is_delta(symbol: str) -> bool:
    return exchange_for(symbol) == DELTA


def atomic_scale(currency: str) -> int:
    """Canonical integer scale for one currency or base asset.

    INR = paise (100), fiat/stablecoins = 1e-6, crypto base assets = 1e-8.
    """
    text = str(currency or "").upper()
    if text == "INR":
        return 100
    if text in ("USDT", "USD", "USDC", "FDUSD"):
        return 1_000_000
    return 100_000_000


__all__ = [
    "DELTA", "BINANCE_SPOT", "BINANCE_FUTURES", "EXCHANGES", "full_symbol",
    "exchange_for", "venue_symbol", "underlying_for", "is_delta",
    "atomic_scale", "BINANCE_ASSETS", "BINANCE_SPOT_WATCHLIST",
    "BINANCE_FUTURES_WATCHLIST", "DELTA_SPOT_WATCHLIST",
]
