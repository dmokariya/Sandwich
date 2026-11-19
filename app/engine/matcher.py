"""Synthetic depth-aware paper matcher.

The matcher is a pure pricing/ledger layer. It does not fetch market data, place
live orders or run a strategy. It consumes an immutable parent order with L2
top-of-book inputs and writes one atomic set of paper orders, positions and a TDS
reserve entry.

Slippage follows ``ARCHITECTURE.md`` §9.2:

    max(ceil(0.5 * spread),
        ceil(impact_bps_e8 * notional / depth / 1e8),
        ceil(0.0010 * mark))

All monetary columns remain integer micro-USDT. ``contract_multiplier`` is stored
in 1e-8 units so fractional BTC/ETH multipliers remain exact; the decimal text is
also preserved in ``metadata_json``.
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_CEILING, ROUND_HALF_UP
from typing import Mapping, Optional, Sequence, Tuple

UNDERLYINGS = frozenset({"BTC", "ETH"})
SIDES = frozenset({"BUY", "SELL"})
OPTION_TYPES = frozenset({"CALL", "PUT"})
MULTIPLIER_SCALE = 100_000_000
SETTLEMENT = "USDT"


class MatcherError(ValueError):
    """Invalid order, market snapshot or atomic fill."""


def _integer(value: object, field: str, *, minimum: Optional[int] = None) -> int:
    if isinstance(value, bool) or isinstance(value, float):
        raise MatcherError("{0} must be an integer".format(field))
    try:
        result = int(value)
    except (TypeError, ValueError) as exc:
        raise MatcherError("{0} must be an integer".format(field)) from exc
    if result != value:
        raise MatcherError("{0} must be an integer".format(field))
    if minimum is not None and result < minimum:
        raise MatcherError("{0} must be >= {1}".format(field, minimum))
    return result


def _ceil_ratio(numerator: int, denominator: int) -> int:
    if denominator <= 0:
        raise MatcherError("denominator must be positive")
    if numerator < 0:
        raise MatcherError("numerator must be non-negative")
    return (numerator + denominator - 1) // denominator


def _round_ratio(numerator: int, denominator: int) -> int:
    if denominator <= 0:
        raise MatcherError("denominator must be positive")
    return int((Decimal(numerator) / Decimal(denominator)).quantize(
        Decimal("1"), rounding=ROUND_HALF_UP))


@dataclass(frozen=True)
class OrderLeg:
    instrument_symbol: str
    underlying: str
    option_type: str
    side: str
    quantity: int
    contract_multiplier_e8: int
    strike_price_micro_usdt: int
    lot_size: int
    best_bid_micro_usdt: int
    best_ask_micro_usdt: int
    mark_price_micro_usdt: int
    depth_notional_micro_usdt: int

    def validate(self) -> None:
        if not self.instrument_symbol:
            raise MatcherError("instrument symbol is required")
        if self.underlying not in UNDERLYINGS:
            raise MatcherError("unsupported underlying")
        if self.option_type not in OPTION_TYPES:
            raise MatcherError("option type must be CALL or PUT")
        if self.side not in SIDES:
            raise MatcherError("side must be BUY or SELL")
        _integer(self.quantity, "quantity", minimum=1)
        _integer(self.contract_multiplier_e8, "contract_multiplier_e8", minimum=1)
        _integer(self.strike_price_micro_usdt, "strike_price_micro_usdt", minimum=1)
        _integer(self.lot_size, "lot_size", minimum=1)
        _integer(self.best_bid_micro_usdt, "best_bid_micro_usdt", minimum=1)
        _integer(self.best_ask_micro_usdt, "best_ask_micro_usdt", minimum=1)
        _integer(self.mark_price_micro_usdt, "mark_price_micro_usdt", minimum=1)
        _integer(self.depth_notional_micro_usdt,
                 "depth_notional_micro_usdt", minimum=1)
        if self.best_ask_micro_usdt < self.best_bid_micro_usdt:
            raise MatcherError("crossed book")


@dataclass(frozen=True)
class ParentOrder:
    parent_trade_id: str
    strategy_id: str
    regime_id: str
    settlement_currency: str
    legs: Tuple[OrderLeg, ...]

    def validate(self) -> None:
        if not self.parent_trade_id or not self.strategy_id or not self.regime_id:
            raise MatcherError("parent id, strategy and regime are required")
        if self.settlement_currency != SETTLEMENT:
            raise MatcherError("matcher currently supports USDT settlement only")
        if not self.legs:
            raise MatcherError("at least one leg is required")
        for leg in self.legs:
            leg.validate()
        if len({leg.underlying for leg in self.legs}) != 1:
            raise MatcherError("all legs must share one underlying")
        if len({leg.instrument_symbol for leg in self.legs}) != len(self.legs):
            raise MatcherError("duplicate instrument leg")


@dataclass(frozen=True)
class MatcherConfig:
    impact_bps_e8: int = 10_000_000  # 0.10 depth-impact coefficient
    taker_rate_e8: int = 30_000      # 0.0003
    premium_cap_e8: int = 10_000_000  # 0.10
    gst_rate_e8: int = 18_000_000    # 0.18
    tds_rate_e8: int = 1_000_000     # 0.01
    mark_floor_e8: int = 100_000     # 0.0010
    half_spread_e8: int = 50_000_000  # 0.50
    cost_model_version: str = "delta-in-1"

    def validate(self) -> None:
        for name in ("impact_bps_e8", "taker_rate_e8", "premium_cap_e8",
                     "gst_rate_e8", "tds_rate_e8", "mark_floor_e8",
                     "half_spread_e8"):
            _integer(getattr(self, name), name, minimum=0)
        if not self.cost_model_version:
            raise MatcherError("cost_model_version is required")


@dataclass(frozen=True)
class Fill:
    leg: OrderLeg
    reference_price_micro_usdt: int
    slippage_micro_usdt: int
    fill_price_micro_usdt: int
    premium_micro_usdt: int
    signed_premium_micro_usdt: int
    exchange_fee_micro_usdt: int
    gst_micro_usdt: int


@dataclass(frozen=True)
class MatcherResult:
    parent_trade_id: str
    fills: Tuple[Fill, ...]
    net_premium_micro_usdt: int
    exchange_fee_micro_usdt: int
    gst_micro_usdt: int
    tds_reserve_micro_usdt: int
    total_friction_micro_usdt: int
    cost_model_version: str


def _notional_micro_usdt(price: int, quantity: int, multiplier_e8: int) -> int:
    return _ceil_ratio(price * quantity * multiplier_e8, MULTIPLIER_SCALE)


def slippage_atomic(leg: OrderLeg, config: MatcherConfig) -> int:
    leg.validate()
    config.validate()
    spread = leg.best_ask_micro_usdt - leg.best_bid_micro_usdt
    reference = (leg.best_ask_micro_usdt if leg.side == "BUY"
                 else leg.best_bid_micro_usdt)
    notional = _notional_micro_usdt(
        reference, leg.quantity, leg.contract_multiplier_e8)
    half_spread = _ceil_ratio(spread * config.half_spread_e8, MULTIPLIER_SCALE)
    depth_impact = _ceil_ratio(
        config.impact_bps_e8 * notional,
        leg.depth_notional_micro_usdt * MULTIPLIER_SCALE)
    mark_floor = _ceil_ratio(
        leg.mark_price_micro_usdt * config.mark_floor_e8, MULTIPLIER_SCALE)
    return max(half_spread, depth_impact, mark_floor)


def _fee(leg: OrderLeg, fill_price: int, config: MatcherConfig) -> Tuple[int, int, int]:
    premium = _notional_micro_usdt(
        fill_price, leg.quantity, leg.contract_multiplier_e8)
    underlying_notional = _notional_micro_usdt(
        leg.mark_price_micro_usdt, leg.quantity, leg.contract_multiplier_e8)
    raw_fee = _round_ratio(
        underlying_notional * config.taker_rate_e8, MULTIPLIER_SCALE)
    cap = _round_ratio(
        premium * config.premium_cap_e8, MULTIPLIER_SCALE)
    exchange_fee = min(raw_fee, cap)
    gst = _round_ratio(exchange_fee * config.gst_rate_e8, MULTIPLIER_SCALE)
    return premium, exchange_fee, gst


def _fills(request: ParentOrder, config: MatcherConfig) -> Tuple[Fill, ...]:
    fills = []
    for leg in request.legs:
        slippage = slippage_atomic(leg, config)
        reference = (leg.best_ask_micro_usdt if leg.side == "BUY"
                     else leg.best_bid_micro_usdt)
        fill_price = (reference + slippage if leg.side == "BUY"
                      else reference - slippage)
        if fill_price <= 0:
            raise MatcherError("slippage consumed the fill price")
        premium, fee, gst = _fee(leg, fill_price, config)
        signed = -premium if leg.side == "BUY" else premium
        fills.append(Fill(
            leg=leg,
            reference_price_micro_usdt=reference,
            slippage_micro_usdt=slippage,
            fill_price_micro_usdt=fill_price,
            premium_micro_usdt=premium,
            signed_premium_micro_usdt=signed,
            exchange_fee_micro_usdt=fee,
            gst_micro_usdt=gst,
        ))
    return tuple(fills)


def _metadata(leg: OrderLeg, fill: Fill) -> str:
    return json.dumps({
        "side": leg.side,
        "option_type": leg.option_type,
        "contract_multiplier_e8": leg.contract_multiplier_e8,
        "contract_multiplier": str(
            Decimal(leg.contract_multiplier_e8) / Decimal(MULTIPLIER_SCALE)),
        "slippage_micro_usdt": fill.slippage_micro_usdt,
        "reference_price_micro_usdt": fill.reference_price_micro_usdt,
    }, sort_keys=True)


def execute_parent(conn: sqlite3.Connection, request: ParentOrder,
                   config: Optional[MatcherConfig] = None) -> MatcherResult:
    """Atomically fill every leg and write orders/positions/tax reserve."""
    cfg = config or MatcherConfig()
    request.validate()
    cfg.validate()
    fills = _fills(request, cfg)
    net_premium = sum(fill.signed_premium_micro_usdt for fill in fills)
    exchange_fee = sum(fill.exchange_fee_micro_usdt for fill in fills)
    gst = sum(fill.gst_micro_usdt for fill in fills)
    gross_positive = sum(fill.premium_micro_usdt for fill in fills
                         if fill.leg.side == "SELL")
    tds_reserve = _round_ratio(gross_positive * cfg.tds_rate_e8,
                               MULTIPLIER_SCALE)

    conn.execute("BEGIN IMMEDIATE")
    try:
        existing = conn.execute(
            "SELECT 1 FROM orders WHERE trade_id = ? LIMIT 1",
            (request.parent_trade_id,)).fetchone()
        if existing is not None:
            raise MatcherError("parent_trade_id already exists")

        for index, fill in enumerate(fills):
            leg = fill.leg
            order_id = "{0}-O{1}".format(request.parent_trade_id, index)
            position_ref = "{0}-P{1}".format(request.parent_trade_id, index)
            conn.execute(
                "INSERT INTO orders (order_id, trade_id, instrument_symbol,"
                " underlying, side, quantity, limit_price_micro_usdt,"
                " fill_price_micro_usdt, premium_micro_usdt, status,"
                " cost_model_version) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (order_id, request.parent_trade_id, leg.instrument_symbol,
                 leg.underlying, leg.side, leg.quantity,
                 fill.fill_price_micro_usdt, fill.fill_price_micro_usdt,
                 fill.premium_micro_usdt, "FILLED", cfg.cost_model_version))
            btc_satoshi = (leg.quantity * leg.contract_multiplier_e8
                           if leg.underlying == "BTC" else None)
            conn.execute(
                "INSERT INTO positions (reference, trade_id, instrument_symbol,"
                " underlying, instrument_type, settlement_currency,"
                " strike_price_micro_usdt, contract_multiplier, lot_size,"
                " btc_quantity_satoshi, status, quantity,"
                " entry_price_micro_usdt, premium_micro_usdt, fees_micro_usdt,"
                " funding_micro_usdt, metadata_json)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (position_ref, request.parent_trade_id, leg.instrument_symbol,
                 leg.underlying, leg.option_type, SETTLEMENT,
                 leg.strike_price_micro_usdt, leg.contract_multiplier_e8,
                 leg.lot_size, btc_satoshi, "OPEN", leg.quantity,
                 fill.fill_price_micro_usdt, fill.premium_micro_usdt,
                 fill.exchange_fee_micro_usdt + fill.gst_micro_usdt, 0,
                 _metadata(leg, fill)))

        if tds_reserve > 0:
            conn.execute(
                "INSERT INTO tax_reserve_entries"
                " (trade_id, currency, amount_micro_usdt, rate_e8, basis)"
                " VALUES (?,?,?,?,?)",
                (request.parent_trade_id, SETTLEMENT, tds_reserve,
                 cfg.tds_rate_e8, "TDS_194S"))
        conn.execute("COMMIT")
    except MatcherError:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    except sqlite3.IntegrityError as exc:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise MatcherError("duplicate paper order or position") from exc
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise

    return MatcherResult(
        parent_trade_id=request.parent_trade_id,
        fills=fills,
        net_premium_micro_usdt=net_premium,
        exchange_fee_micro_usdt=exchange_fee,
        gst_micro_usdt=gst,
        tds_reserve_micro_usdt=tds_reserve,
        total_friction_micro_usdt=exchange_fee + gst,
        cost_model_version=cfg.cost_model_version,
    )


__all__ = [
    "UNDERLYINGS", "SIDES", "OPTION_TYPES", "MULTIPLIER_SCALE", "SETTLEMENT",
    "MatcherError", "OrderLeg", "ParentOrder", "MatcherConfig", "Fill",
    "MatcherResult", "slippage_atomic", "execute_parent",
]
