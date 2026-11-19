"""Synthetic depth-aware paper matcher.

The matcher walks the public L2 book, prices half-spread, depth impact and a
20-bps LTP floor, and writes paper orders/positions atomically. TDS is recorded
only when a position is closed with a positive net settlement.

All monetary values are integer micro-USDT. ``contract_multiplier`` is stored in
1e-8 units so fractional BTC/ETH multipliers remain exact.
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from enum import Enum
from typing import Mapping, Optional, Sequence, Tuple

UNDERLYINGS = frozenset({"BTC", "ETH"})
OPTION_TYPES = frozenset({"CALL", "PUT"})
MULTIPLIER_SCALE = 100_000_000
SETTLEMENT = "USDT"


class MatcherError(ValueError):
    """Invalid order, book, fee or atomic fill."""


class OrderSide(str, Enum):
    BUY = "BUY"
    SELL = "SELL"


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


def _round_signed(numerator: int, denominator: int) -> int:
    if denominator <= 0:
        raise MatcherError("denominator must be positive")
    return int((Decimal(numerator) / Decimal(denominator)).quantize(
        Decimal("1"), rounding=ROUND_HALF_UP))


@dataclass(frozen=True)
class BookLevel:
    price_micro_usdt: int
    size_contracts: int

    def validate(self) -> None:
        _integer(self.price_micro_usdt, "book price", minimum=1)
        _integer(self.size_contracts, "book size", minimum=1)


@dataclass(frozen=True)
class OrderBook:
    instrument_symbol: str
    bids: Tuple[BookLevel, ...]
    asks: Tuple[BookLevel, ...]

    def validate(self) -> None:
        if not self.instrument_symbol:
            raise MatcherError("book instrument symbol is required")
        if not self.bids or not self.asks:
            raise MatcherError("book needs both bids and asks")
        for level in self.bids + self.asks:
            level.validate()
        best_bid = max(level.price_micro_usdt for level in self.bids)
        best_ask = min(level.price_micro_usdt for level in self.asks)
        if best_ask <= best_bid:
            raise MatcherError("crossed or locked book")

    def levels(self, side: OrderSide) -> Tuple[BookLevel, ...]:
        levels = (sorted(self.asks, key=lambda level: level.price_micro_usdt)
                  if side is OrderSide.BUY else
                  sorted(self.bids, key=lambda level: level.price_micro_usdt,
                         reverse=True))
        return tuple(levels)


@dataclass(frozen=True)
class MatcherConfig:
    floor_bps_e8: int = 200_000       # 0.0020 = 20 bps
    illiquidity_step_bps_e8: int = 200_000  # one 20-bps step for unfilled Q
    taker_rate_e8: int = 30_000       # 0.0003
    premium_cap_e8: int = 10_000_000  # 0.10
    gst_rate_e8: int = 18_000_000     # 0.18
    tds_rate_e8: int = 1_000_000      # 0.01
    cost_model_version: str = "delta-in-1"

    def validate(self) -> None:
        for name in ("floor_bps_e8", "illiquidity_step_bps_e8",
                     "taker_rate_e8", "premium_cap_e8", "gst_rate_e8",
                     "tds_rate_e8"):
            _integer(getattr(self, name), name, minimum=0)
        if not self.cost_model_version:
            raise MatcherError("cost_model_version is required")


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
    book: OrderBook
    ltp_micro_usdt: int
    underlying_mark_micro_usdt: int
    expiry_at: str = ""

    def validate(self) -> None:
        if not self.instrument_symbol:
            raise MatcherError("instrument symbol is required")
        if self.underlying not in UNDERLYINGS:
            raise MatcherError("unsupported underlying")
        if self.option_type not in OPTION_TYPES:
            raise MatcherError("option type must be CALL or PUT")
        if self.side not in (OrderSide.BUY.value, OrderSide.SELL.value):
            raise MatcherError("side must be BUY or SELL")
        _integer(self.quantity, "quantity", minimum=1)
        _integer(self.contract_multiplier_e8, "contract_multiplier_e8", minimum=1)
        _integer(self.strike_price_micro_usdt, "strike_price_micro_usdt", minimum=1)
        _integer(self.lot_size, "lot_size", minimum=1)
        _integer(self.ltp_micro_usdt, "ltp_micro_usdt", minimum=1)
        _integer(self.underlying_mark_micro_usdt,
                 "underlying_mark_micro_usdt", minimum=1)
        if self.book.instrument_symbol != self.instrument_symbol:
            raise MatcherError("book symbol does not match leg symbol")
        self.book.validate()


@dataclass(frozen=True)
class ParentOrder:
    parent_trade_id: str
    strategy_id: str
    regime_id: str
    settlement_currency: str
    legs: Tuple[OrderLeg, ...]
    margin_required_micro_usdt: int = 0
    r_contract_micro_usdt: int = 0

    def validate(self) -> None:
        if not self.parent_trade_id or not self.strategy_id or not self.regime_id:
            raise MatcherError("parent id, strategy and regime are required")
        if self.settlement_currency != SETTLEMENT:
            raise MatcherError("matcher currently supports USDT settlement only")
        if not self.legs:
            raise MatcherError("at least one leg is required")
        if len({leg.underlying for leg in self.legs}) != 1:
            raise MatcherError("all legs must share one underlying")
        if len({leg.instrument_symbol for leg in self.legs}) != len(self.legs):
            raise MatcherError("duplicate instrument leg")
        _integer(self.margin_required_micro_usdt,
                 "margin_required_micro_usdt", minimum=0)
        _integer(self.r_contract_micro_usdt,
                 "r_contract_micro_usdt", minimum=0)
        for leg in self.legs:
            leg.validate()


@dataclass(frozen=True)
class Fill:
    leg: OrderLeg
    top_price_micro_usdt: int
    slippage_micro_usdt: int
    fill_price_micro_usdt: int
    premium_micro_usdt: int
    signed_premium_micro_usdt: int
    exchange_fee_micro_usdt: int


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


@dataclass(frozen=True)
class CloseResult:
    parent_trade_id: str
    gross_settlement_micro_usdt: int
    tds_reserve_micro_usdt: int
    closed_positions: int


def _notional(price: int, quantity: int, multiplier_e8: int) -> int:
    return _ceil_ratio(price * quantity * multiplier_e8, MULTIPLIER_SCALE)


def _walk_vwap(book: OrderBook, side: OrderSide, quantity: int,
               config: MatcherConfig) -> Tuple[int, int]:
    levels = book.levels(side)
    remaining = quantity
    notional = 0
    filled = 0
    worst = levels[0].price_micro_usdt
    for level in levels:
        if remaining <= 0:
            break
        take = min(remaining, level.size_contracts)
        notional += take * level.price_micro_usdt
        filled += take
        remaining -= take
        worst = level.price_micro_usdt
    if remaining > 0:
        step = _ceil_ratio(
            worst * config.illiquidity_step_bps_e8, MULTIPLIER_SCALE)
        penalized = worst + max(1, step)
        notional += remaining * penalized
        filled += remaining
        remaining = 0
    if filled <= 0:
        raise MatcherError("empty executable book")
    vwap = _ceil_ratio(notional, filled)
    return vwap, levels[0].price_micro_usdt


def calculate_slippage(book: OrderBook, side: OrderSide, quantity: int,
                       ltp_micro_usdt: int,
                       config: Optional[MatcherConfig] = None) -> int:
    cfg = config or MatcherConfig()
    cfg.validate()
    book.validate()
    quantity = _integer(quantity, "quantity", minimum=1)
    ltp = _integer(ltp_micro_usdt, "ltp_micro_usdt", minimum=1)
    best_bid = max(level.price_micro_usdt for level in book.bids)
    best_ask = min(level.price_micro_usdt for level in book.asks)
    half_spread = _ceil_ratio(best_ask - best_bid, 2)
    vwap, top = _walk_vwap(book, side, quantity, cfg)
    depth_impact = abs(vwap - top)
    floor = _ceil_ratio(ltp * cfg.floor_bps_e8, MULTIPLIER_SCALE)
    return max(half_spread, depth_impact, floor)


def _fee(leg: OrderLeg, fill_price: int, config: MatcherConfig) -> Tuple[int, int]:
    premium = _notional(
        fill_price, leg.quantity, leg.contract_multiplier_e8)
    underlying_notional = _notional(
        leg.underlying_mark_micro_usdt, leg.quantity,
        leg.contract_multiplier_e8)
    raw = _ceil_ratio(
        underlying_notional * config.taker_rate_e8, MULTIPLIER_SCALE)
    cap = _ceil_ratio(premium * config.premium_cap_e8, MULTIPLIER_SCALE)
    return premium, min(raw, cap)


def _fills(request: ParentOrder, config: MatcherConfig) -> Tuple[Fill, ...]:
    fills = []
    for leg in request.legs:
        side = OrderSide(leg.side)
        slippage = calculate_slippage(
            leg.book, side, leg.quantity, leg.ltp_micro_usdt, config)
        best_ask = min(level.price_micro_usdt for level in leg.book.asks)
        best_bid = max(level.price_micro_usdt for level in leg.book.bids)
        top = best_ask if side is OrderSide.BUY else best_bid
        fill_price = (top + slippage if side is OrderSide.BUY
                      else max(1, top - slippage))
        premium, fee = _fee(leg, fill_price, config)
        signed = -premium if side is OrderSide.BUY else premium
        fills.append(Fill(
            leg=leg,
            top_price_micro_usdt=top,
            slippage_micro_usdt=slippage,
            fill_price_micro_usdt=fill_price,
            premium_micro_usdt=premium,
            signed_premium_micro_usdt=signed,
            exchange_fee_micro_usdt=fee,
        ))
    return tuple(fills)


def _metadata(leg: OrderLeg, fill: Fill, strategy_id: str) -> str:
    return json.dumps({
        "strategy_id": strategy_id,
        "expiry_at": leg.expiry_at,
        "side": leg.side,
        "option_type": leg.option_type,
        "contract_multiplier_e8": leg.contract_multiplier_e8,
        "contract_multiplier": str(
            Decimal(leg.contract_multiplier_e8) / Decimal(MULTIPLIER_SCALE)),
        "slippage_micro_usdt": fill.slippage_micro_usdt,
        "top_price_micro_usdt": fill.top_price_micro_usdt,
    }, sort_keys=True)


def execute_parent(conn: sqlite3.Connection, request: ParentOrder,
                   config: Optional[MatcherConfig] = None) -> MatcherResult:
    """Atomically fill every leg and write paper orders and positions."""
    cfg = config or MatcherConfig()
    request.validate()
    cfg.validate()
    fills = _fills(request, cfg)
    net_premium = sum(fill.signed_premium_micro_usdt for fill in fills)
    exchange_fee = sum(fill.exchange_fee_micro_usdt for fill in fills)
    gst = _ceil_ratio(exchange_fee * cfg.gst_rate_e8, MULTIPLIER_SCALE)

    conn.execute("BEGIN IMMEDIATE")
    try:
        if conn.execute(
                "SELECT 1 FROM orders WHERE trade_id = ? LIMIT 1",
                (request.parent_trade_id,)).fetchone() is not None:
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
                 fill.exchange_fee_micro_usdt, 0, _metadata(leg, fill, request.strategy_id)))
        conn.execute(
            "INSERT INTO trade_risk (trade_id, margin_requirement_micro_usdt,"
            " r_contract_micro_usdt, created_at) VALUES (?,?,?,?)",
            (request.parent_trade_id, request.margin_required_micro_usdt,
             request.r_contract_micro_usdt, _now_iso()))
        friction = exchange_fee + gst
        if friction > 0:
            conn.execute(
                "UPDATE account_balances SET balance_micro_usdt ="
                " balance_micro_usdt - ?, updated_at = ?"
                " WHERE account_id = 'PAPER_TRADING_MAIN' AND currency = 'USDT'",
                (friction, _now_iso()))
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
        tds_reserve_micro_usdt=0,
        total_friction_micro_usdt=exchange_fee + gst,
        cost_model_version=cfg.cost_model_version,
    )


def settle_parent(conn: sqlite3.Connection,
                  parent_trade_id: str,
                  exit_prices_micro_usdt: Mapping[str, int],
                  config: Optional[MatcherConfig] = None) -> CloseResult:
    """Close every open position of a parent and reserve TDS on positive P&L."""
    cfg = config or MatcherConfig()
    cfg.validate()
    if not parent_trade_id:
        raise MatcherError("parent_trade_id is required")
    if not isinstance(exit_prices_micro_usdt, Mapping):
        raise MatcherError("exit prices mapping is required")

    conn.execute("BEGIN IMMEDIATE")
    try:
        rows = conn.execute(
            "SELECT id, reference, quantity, contract_multiplier,"
            " entry_price_micro_usdt, metadata_json"
            " FROM positions WHERE trade_id = ? AND status <> 'CLOSED'"
            " ORDER BY id", (parent_trade_id,)).fetchall()
        if not rows:
            raise MatcherError("no open positions for parent")
        gross = 0
        closed = 0
        for row in rows:
            reference = row[1]
            if reference not in exit_prices_micro_usdt:
                raise MatcherError("missing exit price for {0}".format(reference))
            exit_price = _integer(
                exit_prices_micro_usdt[reference], "exit price", minimum=1)
            quantity = _integer(row[2], "position quantity", minimum=1)
            multiplier_e8 = _integer(
                row[3], "position contract multiplier", minimum=1)
            entry = _integer(row[4], "entry price", minimum=1)
            metadata = json.loads(row[5] or "{}")
            side = metadata.get("side")
            if side not in (OrderSide.BUY.value, OrderSide.SELL.value):
                raise MatcherError("position metadata has no valid side")
            delta = (exit_price - entry if side == OrderSide.BUY.value
                     else entry - exit_price)
            pnl = _round_signed(
                delta * quantity * multiplier_e8, MULTIPLIER_SCALE)
            gross += pnl
            conn.execute(
                "UPDATE positions SET status='CLOSED',"
                " exit_price_micro_usdt=?, closed_at=?, pnl_micro_usdt=?"
                " WHERE id=?",
                (exit_price, _now_iso(), pnl, row[0]))
            closed += 1
        tds = (_ceil_ratio(gross * cfg.tds_rate_e8, MULTIPLIER_SCALE)
               if gross > 0 else 0)
        if tds > 0:
            conn.execute(
                "INSERT INTO tax_reserve_entries"
                " (trade_id, currency, amount_micro_usdt, rate_e8, basis)"
                " VALUES (?,?,?,?,?)",
                (parent_trade_id, SETTLEMENT, tds, cfg.tds_rate_e8, "TDS_194S"))
        net_settlement = gross - tds
        conn.execute(
            "UPDATE account_balances SET balance_micro_usdt ="
            " balance_micro_usdt + ?, updated_at = ?"
            " WHERE account_id = 'PAPER_TRADING_MAIN' AND currency = 'USDT'",
            (net_settlement, _now_iso()))
        conn.execute("COMMIT")
    except MatcherError:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    except sqlite3.IntegrityError as exc:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise MatcherError("could not close parent positions") from exc
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise

    return CloseResult(
        parent_trade_id=parent_trade_id,
        gross_settlement_micro_usdt=gross,
        tds_reserve_micro_usdt=tds,
        closed_positions=closed,
    )


def _now_iso() -> str:
    import datetime as dt
    return dt.datetime.now(dt.timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


__all__ = [
    "UNDERLYINGS", "OPTION_TYPES", "MULTIPLIER_SCALE", "SETTLEMENT",
    "MatcherError", "OrderSide", "BookLevel", "OrderBook", "OrderLeg",
    "ParentOrder", "MatcherConfig", "Fill", "MatcherResult", "CloseResult",
    "calculate_slippage", "execute_parent", "settle_parent",
]
