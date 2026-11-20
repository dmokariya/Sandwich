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
from dataclasses import dataclass, field, replace
from decimal import Decimal, ROUND_HALF_UP
from enum import Enum
from typing import Mapping, Optional, Sequence, Tuple

from app import logbook
from app.domain import universe, wallet
from app.engine import learning, scorecard

UNDERLYINGS = universe.UNDERLYINGS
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
    allow_partial: bool = False
    min_fill_ratio_e8: int = 10_000_000  # 10% of the requested parent
    cost_model_version: str = "delta-in-1"

    def validate(self) -> None:
        for name in ("floor_bps_e8", "illiquidity_step_bps_e8",
                     "taker_rate_e8", "premium_cap_e8", "gst_rate_e8",
                     "tds_rate_e8"):
            _integer(getattr(self, name), name, minimum=0)
        if not self.cost_model_version:
            raise MatcherError("cost_model_version is required")
        _integer(self.min_fill_ratio_e8, "min_fill_ratio_e8", minimum=0)
        if self.min_fill_ratio_e8 > MULTIPLIER_SCALE:
            raise MatcherError("min_fill_ratio_e8 must be <= 1e8")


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
    exchange: str = "DELTA_INDIA"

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
    r_plan_micro_usdt: int = 0
    signal_key: str = ""
    signal_metadata: Mapping[str, str] = field(default_factory=dict)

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
        _integer(self.r_plan_micro_usdt, "r_plan_micro_usdt", minimum=1)
        for leg in self.legs:
            leg.validate()
        if self.signal_key and not isinstance(self.signal_key, str):
            raise MatcherError("signal_key must be text")


@dataclass(frozen=True)
class Fill:
    leg: OrderLeg
    top_price_micro_usdt: int
    slippage_micro_usdt: int
    fill_price_micro_usdt: int
    premium_micro_usdt: int
    signed_premium_micro_usdt: int
    exchange_fee_micro_usdt: int
    partial: bool = False
    requested_quantity: int = 0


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
    entry_friction_micro_usdt: int = 0
    exit_friction_micro_usdt: int = 0
    net_realized_pnl_micro_usdt: int = 0
    outcome: str = "SCRATCH"
    r_multiple: Optional[Decimal] = None
    score_delta: int = 0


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
    return _fee_components(
        fill_price, leg.quantity, leg.contract_multiplier_e8,
        leg.underlying_mark_micro_usdt, config)


def _fee_components(price: int, quantity: int, multiplier_e8: int,
                    underlying_mark: int,
                    config: MatcherConfig) -> Tuple[int, int]:
    """Return ``(premium, exchange_fee)`` for one option leg."""
    premium = _notional(price, quantity, multiplier_e8)
    underlying_notional = _notional(underlying_mark, quantity, multiplier_e8)
    raw = _ceil_ratio(
        underlying_notional * config.taker_rate_e8, MULTIPLIER_SCALE)
    cap = _ceil_ratio(premium * config.premium_cap_e8, MULTIPLIER_SCALE)
    return premium, min(raw, cap)


def estimate_round_trip_friction(legs: Sequence[OrderLeg],
                                 config: Optional[MatcherConfig] = None) -> int:
    """Estimate entry+exit fees, GST and one exit slippage for a parent.

    The entry fill already carries its own slippage and the exit plan is
    anchored to that fill, so only the exit slippage is charged here. The
    result is the minimum gross premium a parent must capture to break even.
    """
    cfg = config or MatcherConfig()
    cfg.validate()
    total = 0
    for leg in legs:
        side = OrderSide(leg.side)
        if side is OrderSide.BUY:
            top = min(level.price_micro_usdt for level in leg.book.asks)
        else:
            top = max(level.price_micro_usdt for level in leg.book.bids)
        _premium, fee = _fee_components(
            top, leg.quantity, leg.contract_multiplier_e8,
            leg.underlying_mark_micro_usdt, cfg)
        gst = _ceil_ratio(fee * cfg.gst_rate_e8, MULTIPLIER_SCALE)
        slippage = calculate_slippage(
            leg.book, side, leg.quantity, leg.ltp_micro_usdt, cfg)
        exit_slippage = _ceil_ratio(
            slippage * leg.quantity * leg.contract_multiplier_e8,
            MULTIPLIER_SCALE)
        total += 2 * (fee + gst) + exit_slippage
    return total


def _fills(request: ParentOrder, config: MatcherConfig) -> Tuple[Fill, ...]:
    fills = []
    quantities = [leg.quantity for leg in request.legs]
    if config.allow_partial:
        available = []
        for leg in request.legs:
            levels = leg.book.levels(OrderSide(leg.side))
            depth = sum(level.size_contracts for level in levels)
            available.append(min(leg.quantity, depth))
        ratios = [available[i] / request.legs[i].quantity
                  for i in range(len(request.legs))]
        factor = min(ratios) if ratios else 0
        if factor * MULTIPLIER_SCALE < config.min_fill_ratio_e8:
            raise MatcherError("insufficient depth for a viable partial fill")
        quantities = [max(1, int(request.legs[i].quantity * factor))
                      for i in range(len(request.legs))]
    for index, leg in enumerate(request.legs):
        quantity = quantities[index]
        side = OrderSide(leg.side)
        slippage = calculate_slippage(
            leg.book, side, quantity, leg.ltp_micro_usdt, config)
        best_ask = min(level.price_micro_usdt for level in leg.book.asks)
        best_bid = max(level.price_micro_usdt for level in leg.book.bids)
        top = best_ask if side is OrderSide.BUY else best_bid
        fill_price = (top + slippage if side is OrderSide.BUY
                      else max(1, top - slippage))
        filled_leg = replace(leg, quantity=quantity)
        premium, fee = _fee(filled_leg, fill_price, config)
        signed = -premium if side is OrderSide.BUY else premium
        fills.append(Fill(
            leg=filled_leg,
            top_price_micro_usdt=top,
            slippage_micro_usdt=slippage,
            fill_price_micro_usdt=fill_price,
            premium_micro_usdt=premium,
            signed_premium_micro_usdt=signed,
            exchange_fee_micro_usdt=fee,
            partial=(quantity < leg.quantity),
            requested_quantity=leg.quantity,
        ))
    return tuple(fills)


def _metadata(leg: OrderLeg, fill: Fill, strategy_id: str, regime_id: str,
              r_plan_micro_usdt: int, entry_gst_micro_usdt: int) -> str:
    return json.dumps({
        "strategy_id": strategy_id,
        "regime_id": regime_id,
        "exchange": leg.exchange,
        "r_plan_micro_usdt": r_plan_micro_usdt,
        "expiry_at": leg.expiry_at,
        "side": leg.side,
        "option_type": leg.option_type,
        "contract_multiplier_e8": leg.contract_multiplier_e8,
        "contract_multiplier": str(
            Decimal(leg.contract_multiplier_e8) / Decimal(MULTIPLIER_SCALE)),
        "underlying_mark_micro_usdt": leg.underlying_mark_micro_usdt,
        "entry_gst_micro_usdt": entry_gst_micro_usdt,
        "slippage_micro_usdt": fill.slippage_micro_usdt,
        "top_price_micro_usdt": fill.top_price_micro_usdt,
        "partial_fill": 1 if fill.partial else 0,
        "requested_quantity": fill.requested_quantity or leg.quantity,
    }, sort_keys=True)


def _wallet_seeded(conn: sqlite3.Connection) -> bool:
    try:
        return conn.execute(
            "SELECT COUNT(*) FROM wallet_balances").fetchone()[0] > 0
    except sqlite3.Error:
        return False


def _post_wallet(conn: sqlite3.Connection, exchange: str, entry_type: str,
                 amount: int, reference: str) -> None:
    if amount == 0 or not _wallet_seeded(conn):
        return
    wallet.post(conn, exchange, "USDT", entry_type, amount, reference)


def _require_paper_account(conn: sqlite3.Connection) -> None:
    row = conn.execute(
        "SELECT 1 FROM account_balances WHERE account_id = 'PAPER_TRADING_MAIN'"
        " AND currency = 'USDT'").fetchone()
    if row is None:
        raise MatcherError("paper account is not seeded")


def execute_parent(conn: sqlite3.Connection, request: ParentOrder,
                   config: Optional[MatcherConfig] = None) -> MatcherResult:
    """Atomically fill every leg and write paper orders and positions."""
    cfg = config or MatcherConfig()
    request.validate()
    cfg.validate()
    fills = _fills(request, cfg)
    net_premium = sum(fill.signed_premium_micro_usdt for fill in fills)
    exchange_fee = sum(fill.exchange_fee_micro_usdt for fill in fills)
    # GST is attributed per leg so the close path can reconstruct exact net
    # P&L for each position instead of guessing a parent-level share.
    leg_gst = tuple(
        _ceil_ratio(fill.exchange_fee_micro_usdt * cfg.gst_rate_e8,
                    MULTIPLIER_SCALE)
        for fill in fills)
    gst = sum(leg_gst)

    conn.execute("BEGIN IMMEDIATE")
    try:
        _require_paper_account(conn)
        if conn.execute(
                "SELECT 1 FROM orders WHERE trade_id = ? LIMIT 1",
                (request.parent_trade_id,)).fetchone() is not None:
            raise MatcherError("parent_trade_id already exists")

        for index, fill in enumerate(fills):
            leg = fill.leg
            order_id = "{0}-O{1}".format(request.parent_trade_id, index)
            position_ref = "{0}-P{1}".format(request.parent_trade_id, index)
            conn.execute(
                "INSERT INTO orders (order_id, trade_id, exchange,"
                " instrument_symbol, underlying, side, quantity,"
                " limit_price_micro_usdt, fill_price_micro_usdt,"
                " premium_micro_usdt, status, cost_model_version)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (order_id, request.parent_trade_id, leg.exchange,
                 leg.instrument_symbol, leg.underlying, leg.side, leg.quantity,
                 fill.fill_price_micro_usdt, fill.fill_price_micro_usdt,
                 fill.premium_micro_usdt,
                 "PARTIALLY_FILLED" if fill.partial else "FILLED",
                 cfg.cost_model_version))
            btc_satoshi = (leg.quantity * leg.contract_multiplier_e8
                           if leg.underlying == "BTC" else None)
            conn.execute(
                "INSERT INTO positions (reference, trade_id, exchange,"
                " instrument_symbol, underlying, instrument_type,"
                " settlement_currency, strike_price_micro_usdt,"
                " contract_multiplier, lot_size, btc_quantity_satoshi,"
                " base_quantity_units, base_scale, status, quantity,"
                " entry_price_micro_usdt, premium_micro_usdt, fees_micro_usdt,"
                " funding_micro_usdt, metadata_json)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (position_ref, request.parent_trade_id, leg.exchange,
                 leg.instrument_symbol, leg.underlying, leg.option_type,
                 SETTLEMENT, leg.strike_price_micro_usdt,
                 leg.contract_multiplier_e8, leg.lot_size, btc_satoshi,
                 btc_satoshi, 100_000_000, "OPEN", leg.quantity,
                 fill.fill_price_micro_usdt, fill.premium_micro_usdt,
                 fill.exchange_fee_micro_usdt, 0,
                 _metadata(leg, fill, request.strategy_id,
                           request.regime_id, request.r_plan_micro_usdt,
                           leg_gst[index])))
        conn.execute(
            "INSERT INTO trade_risk (trade_id, margin_requirement_micro_usdt,"
            " r_contract_micro_usdt, created_at) VALUES (?,?,?,?)",
            (request.parent_trade_id, request.margin_required_micro_usdt,
             request.r_contract_micro_usdt, _now_iso()))
        if request.signal_key:
            meta = dict(request.signal_metadata)
            conn.execute(
                "INSERT INTO signal_events (signal_key, strategy_id,"
                " exchange, underlying, candle_open_at, direction, trade_id,"
                " instrument_class, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                (request.signal_key, request.strategy_id,
                 request.legs[0].exchange, meta.get("underlying", ""),
                 meta.get("candle_open_at", ""), meta.get("direction", ""),
                 request.parent_trade_id, "OPTION", _now_iso()))
        friction = exchange_fee + gst
        if friction > 0:
            conn.execute(
                "UPDATE account_balances SET balance_micro_usdt ="
                " balance_micro_usdt - ?, updated_at = ?"
                " WHERE account_id = 'PAPER_TRADING_MAIN' AND currency = 'USDT'",
                (friction, _now_iso()))
        _post_wallet(conn, request.legs[0].exchange if request.legs else "DELTA_INDIA",
                     "ENTRY_FEE", -friction, request.parent_trade_id)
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
                  config: Optional[MatcherConfig] = None,
                  underlying_marks_micro_usdt: Optional[Mapping[str, int]] = None,
                  exit_reason: str = "MANUAL"
                  ) -> CloseResult:
    """Close every open position and update the entry bucket atomically.

    Net realized P&L is reconstructed from every applicable cost:

    ``gross - entry fees - entry GST - exit fees - exit GST - TDS reserve``

    The parent close, both position updates, the TDS reserve, the bucket
    counters and the ``score_events`` row commit in one transaction.
    """
    cfg = config or MatcherConfig()
    cfg.validate()
    if not parent_trade_id:
        raise MatcherError("parent_trade_id is required")
    if not isinstance(exit_prices_micro_usdt, Mapping):
        raise MatcherError("exit prices mapping is required")

    conn.execute("BEGIN IMMEDIATE")
    try:
        _require_paper_account(conn)
        rows = conn.execute(
            "SELECT id, reference, quantity, contract_multiplier,"
            " entry_price_micro_usdt, metadata_json, fees_micro_usdt,"
            " underlying, instrument_symbol"
            " FROM positions WHERE trade_id = ? AND status <> 'CLOSED'"
            " ORDER BY id", (parent_trade_id,)).fetchall()
        if not rows:
            raise MatcherError("no open positions for parent")
        gross = 0
        entry_friction = 0
        exit_friction = 0
        net_before_tds = 0
        closed = 0
        strategy_ids = set()
        regime_ids = set()
        r_plans = set()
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
            strategy_id = metadata.get("strategy_id")
            regime_id = metadata.get("regime_id")
            underlying_mark = _integer(
                metadata.get("underlying_mark_micro_usdt"),
                "underlying mark", minimum=1)
            exit_mark = underlying_mark
            if underlying_marks_micro_usdt:
                observed = underlying_marks_micro_usdt.get(row[7])
                if (isinstance(observed, int) and not isinstance(observed, bool)
                        and observed > 0):
                    exit_mark = observed
            entry_gst = _integer(
                metadata.get("entry_gst_micro_usdt", 0),
                "entry GST", minimum=0)
            r_plan = metadata.get("r_plan_micro_usdt") or 0
            if not isinstance(strategy_id, str) or not strategy_id:
                raise MatcherError("position metadata has no strategy_id")
            if not isinstance(regime_id, str) or not regime_id:
                raise MatcherError("position metadata has no regime_id")
            strategy_ids.add(strategy_id)
            regime_ids.add(regime_id)
            if isinstance(r_plan, int) and not isinstance(r_plan, bool):
                r_plans.add(r_plan)

            delta = (exit_price - entry if side == OrderSide.BUY.value
                     else entry - exit_price)
            leg_gross = _round_signed(
                delta * quantity * multiplier_e8, MULTIPLIER_SCALE)
            _premium, exit_fee = _fee_components(
                exit_price, quantity, multiplier_e8, exit_mark, cfg)
            exit_gst = _ceil_ratio(
                exit_fee * cfg.gst_rate_e8, MULTIPLIER_SCALE)
            entry_fee = _integer(
                row[6] or 0, "entry fee", minimum=0)
            leg_net = (leg_gross - entry_fee - entry_gst
                       - exit_fee - exit_gst)
            gross += leg_gross
            entry_friction += entry_fee + entry_gst
            exit_friction += exit_fee + exit_gst
            net_before_tds += leg_net
            conn.execute(
                "UPDATE positions SET status='CLOSED',"
                " exit_price_micro_usdt=?, closed_at=?, pnl_micro_usdt=?"
                " WHERE id=?",
                (exit_price, _now_iso(), leg_net, row[0]))
            closed += 1

        if len(strategy_ids) != 1 or len(regime_ids) != 1:
            raise MatcherError("parent legs disagree on strategy or regime")
        if not r_plans or max(r_plans) <= 0:
            raise MatcherError("R_plan is required for R-multiple classification")
        strategy_id = next(iter(strategy_ids))
        regime_id = next(iter(regime_ids))
        r_plan = max(r_plans)

        tds = (_ceil_ratio(gross * cfg.tds_rate_e8, MULTIPLIER_SCALE)
               if gross > 0 else 0)
        if tds > 0:
            conn.execute(
                "INSERT INTO tax_reserve_entries"
                " (trade_id, currency, amount_micro_usdt, rate_e8, basis)"
                " VALUES (?,?,?,?,?)",
                (parent_trade_id, SETTLEMENT, tds, cfg.tds_rate_e8, "TDS_194S"))
        net_realized = net_before_tds - tds
        # Entry friction was debited at execute_parent; the close credits the
        # gross settlement less exit friction and the TDS reserve.
        balance_delta = gross - exit_friction - tds
        conn.execute(
            "UPDATE account_balances SET balance_micro_usdt ="
            " balance_micro_usdt + ?, updated_at = ?"
            " WHERE account_id = 'PAPER_TRADING_MAIN' AND currency = 'USDT'",
            (balance_delta, _now_iso()))
        _post_wallet(conn, "DELTA_INDIA", "REALISED_PNL", gross,
                     parent_trade_id)
        _post_wallet(conn, "DELTA_INDIA", "EXIT_FEE",
                     -(exit_friction + tds), parent_trade_id)
        outcome = scorecard.apply_trade_locked(
            conn, parent_trade_id, strategy_id, regime_id,
            net_realized, r_plan)
        try:
            side = str(json.loads(rows[0][5] or "{}").get("side") or "LONG")
            learning.record_outcome(
                conn, parent_trade_id, strategy_id, str(rows[0][8]),
                "DELTA_INDIA", "LONG" if side == "BUY" else "SHORT",
                regime_id, outcome.outcome.value, gross, net_realized,
                entry_friction + exit_friction, 0, _now_iso())
        except Exception as exc:
            logbook.log_exception(
                "learning", "option outcome was not recorded", exc,
                {"trade_id": parent_trade_id})
        conn.execute(
            "INSERT INTO exit_events (trade_id, exit_reason,"
            " exit_price_micro_usdt, net_pnl_micro_usdt, metadata_json,"
            " created_at) VALUES (?,?,?,?,?,?)",
            (parent_trade_id, exit_reason,
             max(int(value) for value in exit_prices_micro_usdt.values()),
             net_realized,
             json.dumps({"instrument_class": "OPTION",
                         "legs": len(rows),
                         "exit_prices": dict(exit_prices_micro_usdt),
                         "entry_friction_micro_usdt": entry_friction,
                         "exit_friction_micro_usdt": exit_friction},
                        sort_keys=True), _now_iso()))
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
        entry_friction_micro_usdt=entry_friction,
        exit_friction_micro_usdt=exit_friction,
        net_realized_pnl_micro_usdt=net_realized,
        outcome=outcome.outcome.value,
        r_multiple=outcome.r_multiple,
        score_delta=outcome.score_delta,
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
