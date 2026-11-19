"""The frozen instrument universe register and instrument classes.

One source of truth for every module that must agree on which underlyings and
instrument classes are authorised. The register mirrors Constitution Annex A
(owner amendment 2.0.0):

* option underlyings — the verified-chain register, currently BTC and ETH;
* perpetual underlyings — BTC, ETH, SOL and XRP, now tradable as directional
  execution instruments and still usable as a delta hedge;
* spot pairs — the venue lists crypto/INR spot only (``BTC_INR`` and peers).
  They are authorised as a paper instrument class; eligibility is decided by
  the Liquidity Gate, never by this register.

Nothing here may be mutated at runtime. A new underlying or instrument class
requires an owner amendment to Annex A, a schema migration and a new hash pin.
"""
from __future__ import annotations

from typing import Optional

# Verified European option chains (Annex A.1).
OPTION_UNDERLYINGS = ("BTC", "ETH")

# Perpetuals admitted as directional instruments and hedges (Annex A.2).
PERPETUAL_UNDERLYINGS = ("BTC", "ETH", "SOL", "XRP")
HEDGE_UNDERLYINGS = PERPETUAL_UNDERLYINGS

# Spot pairs verified on the venue (Annex A.3). Delta Exchange India lists
# crypto/INR spot only; there is no crypto/USDT spot pair and no BTCETH pair.
SPOT_UNDERLYINGS = ("BTC", "ETH", "SOL", "XRP")

# Seed register. Amendment 3.0 makes the universe discoverable: a venue's
# verified base asset may be registered at runtime, and the persisted
# ``universe_assets`` table is the audit trail. These majors are always seeded
# so a fresh database is usable before the first discovery sweep.
SEED_ASSETS = (
    "BTC", "ETH", "SOL", "XRP", "BNB", "DOGE", "ADA", "AVAX", "LINK", "DOT",
    "LTC", "BCH", "TRX", "ATOM", "NEAR", "APT", "ARB", "OP", "SUI", "TON",
    "SHIB", "PEPE", "WIF", "BONK", "XLM", "HBAR", "ICP", "FIL", "INJ", "TIA",
    "SEI", "ETC", "UNI", "AAVE", "ENA", "ONDO", "WLD", "FET", "RNDR", "JUP",
    "PYTH", "STRK", "ZK", "MKR", "CRV", "SAND", "MANA", "GALA", "THETA",
    "ALGO", "VET", "EOS", "XTZ", "KSM", "FLOW", "CHZ", "AXS", "ENS", "LDO",
    "COMP", "SNX", "DYDX", "GRT", "IMX", "STX", "RPL", "BLUR", "WOO",
    "KAVA", "ROSE", "CFX", "MINA", "AR", "JTO", "PENDLE", "EIGEN", "W",
    "ZRO", "BLAST", "NOT", "USDT", "USDC", "INR", "USD",
)
DISCOVERED_ASSETS = set(SEED_ASSETS)

# Every authorised underlying (dynamic, seed + verified discoveries).
UNDERLYINGS = frozenset(DISCOVERED_ASSETS)

# Venue perpetual symbol per underlying.
PERPETUAL_SYMBOLS = {
    "BTC": "BTCUSD",
    "ETH": "ETHUSD",
    "SOL": "SOLUSD",
    "XRP": "XRPUSD",
}

# Venue spot symbol per underlying (verified 2026-11-20).
SPOT_SYMBOLS = {
    "BTC": "BTC_INR",
    "ETH": "ETH_INR",
    "SOL": "SOL_INR",
    "XRP": "XRP_INR",
}

# Paper spot lot. The venue quotes spot in INR per whole base unit with a
# 1e-6 base minimum. The paper engine keeps quantities integral, so one stored
# spot "contract" is a fixed base-asset slice expressed in 1e-8 units. These are
# accounting metadata, not invented symbols or prices; the fill price is always
# the real public book converted at the statutory reference rate.
SPOT_PAPER_MULTIPLIER_E8 = {
    "BTC": 10_000,          # 0.0001 BTC
    "ETH": 100_000,         # 0.001 ETH
    "SOL": 1_000_000,       # 0.01 SOL
    "XRP": 100_000_000,     # 1 XRP
}
SPOT_PAPER_QUANTITY = {
    "BTC": 1,
    "ETH": 10,
    "SOL": 10,
    "XRP": 10,
}

# Instrument classes admitted by the execution engine.
INSTRUMENT_CLASSES = ("OPTION", "PERP", "FUTURE", "SPOT")
INSTRUMENT_TYPES = ("CALL", "PUT", "PERP", "FUTURE", "SPOT")
OPTION_TYPES = ("CALL", "PUT")

# Option chains exist only where the venue lists them.
OPTION_UNDERLYING_SET = frozenset(OPTION_UNDERLYINGS)


def register_asset(value: object, source: str = "discovery") -> Optional[str]:
    """Register a verified venue base asset and return its exact token.

    Registration is the only way to widen the runtime register. It is called
    after public metadata validation, never from a score or a free-form UI
    input. Prefix matching is still forbidden.
    """
    text = str(value or "").strip().upper()
    if not text or len(text) > 24 or not all(
            ch.isalnum() or ch in "._-" for ch in text):
        return None
    if text not in DISCOVERED_ASSETS:
        DISCOVERED_ASSETS.add(text)
    global UNDERLYINGS
    UNDERLYINGS = frozenset(DISCOVERED_ASSETS)
    return text


def is_authorised(value: object) -> bool:
    return normalize_underlying(value) is not None


def normalize_underlying(value: object) -> Optional[str]:
    """Return the exact register token, or ``None``.

    Matching is exact. Prefix matching is forbidden: the venue lists
    ``ETHFIUSD`` and a prefix rule would silently file it as ``ETH``.
    """
    text = str(value or "").strip().upper()
    if text in DISCOVERED_ASSETS:
        return text
    return None


def perpetual_symbol(underlying: str) -> Optional[str]:
    """Return the venue perpetual symbol for an authorised underlying."""
    return PERPETUAL_SYMBOLS.get(str(underlying or "").strip().upper())


def spot_symbol(underlying: str) -> Optional[str]:
    """Return the venue spot symbol for an authorised underlying."""
    return SPOT_SYMBOLS.get(str(underlying or "").strip().upper())


def instrument_class(instrument_type: object) -> Optional[str]:
    """Map a stored instrument type to its execution class."""
    text = str(instrument_type or "").strip().upper()
    if text in OPTION_TYPES:
        return "OPTION"
    if text == "PERP":
        return "PERP"
    if text == "FUTURE":
        return "FUTURE"
    if text == "SPOT":
        return "SPOT"
    return None


def class_types(instrument_class_name: object) -> tuple:
    """Return the stored instrument types belonging to one class."""
    text = str(instrument_class_name or "").strip().upper()
    if text == "OPTION":
        return OPTION_TYPES
    if text == "PERP":
        return ("PERP",)
    if text == "FUTURE":
        return ("FUTURE",)
    if text == "SPOT":
        return ("SPOT",)
    return ()


def symbol_for(underlying: str, instrument_class_name: str) -> Optional[str]:
    """Return the venue symbol for a (underlying, class) pair, or ``None``."""
    text = str(instrument_class_name or "").strip().upper()
    if text == "PERP":
        return perpetual_symbol(underlying)
    if text == "SPOT":
        return spot_symbol(underlying)
    return None


def spot_multiplier_e8(underlying: str) -> Optional[int]:
    return SPOT_PAPER_MULTIPLIER_E8.get(
        str(underlying or "").strip().upper())


def spot_quantity(underlying: str) -> Optional[int]:
    return SPOT_PAPER_QUANTITY.get(str(underlying or "").strip().upper())


__all__ = [
    "OPTION_UNDERLYINGS", "PERPETUAL_UNDERLYINGS", "HEDGE_UNDERLYINGS",
    "SPOT_UNDERLYINGS", "UNDERLYINGS", "PERPETUAL_SYMBOLS", "SPOT_SYMBOLS",
    "SPOT_PAPER_MULTIPLIER_E8", "SPOT_PAPER_QUANTITY",
    "SEED_ASSETS", "DISCOVERED_ASSETS", "INSTRUMENT_CLASSES",
    "INSTRUMENT_TYPES", "OPTION_TYPES", "OPTION_UNDERLYING_SET",
    "normalize_underlying", "register_asset", "is_authorised",
    "perpetual_symbol", "spot_symbol", "instrument_class", "class_types",
    "symbol_for", "spot_multiplier_e8", "spot_quantity",
]
