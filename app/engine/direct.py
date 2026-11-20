"""Paper execution and settlement for perpetual and spot instruments.

Options are matched by ``app.engine.matcher`` because a multi-leg option parent
has a bounded contractual payoff. Perpetuals and spot are linear instruments and
must not borrow option payoff assumptions. This module therefore owns:

* depth-aware entry and exit for ``PERP`` and ``SPOT``;
* perpetual funding at 00:00/08:00/16:00 UTC;
* initial/maintenance margin and liquidation-distance metadata;
* spot cash and inventory accounting;
* one atomic transaction per parent, one score event per closed parent.

All money is integer micro-USDT. The only float in the file is none: every
calculation is integer or exact ``Decimal``.
"""
from __future__ import annotations

import datetime as dt
import json
import sqlite3
from dataclasses import dataclass, field, replace, replace
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Dict, Mapping, Optional, Tuple

from app import logbook
from app.domain import universe, wallet
from app.engine import learning, matcher, scorecard

UTC = dt.timezone.utc
MULTIPLIER_SCALE = 100_000_000
SETTLEMENT = "USDT"
PERP = "PERP"
FUTURE = "FUTURE"
SPOT = "SPOT"
DIRECT_CLASSES = (PERP, FUTURE, SPOT)
FUNDING_HOURS_UTC = (0, 8, 16)


class DirectError(ValueError):
    """Invalid linear-instrument order, fill or settlement."""


@dataclass(frozen=True)
class DirectConfig:
    perp_taker_rate_e8: int = 50_000          # 0.05% of notional
    spot_taker_rate_e8: int = 100_000         # 0.10% of notional
    spot_buy_fee_rate_e8: int = 0             # venue: zero commission on buy
    gst_rate_e8: int = 18_000_000             # 18% on the exchange fee
    tds_rate_e8: int = 1_000_000              # 1% reserve on positive gross
    floor_bps_e8: int = 200_000               # 20 bps LTP floor
    illiquidity_step_bps_e8: int = 200_000
    maintenance_margin_e8: int = 50_000_000   # 50% initial (venue: 0.5)
    allow_partial: bool = False
    min_fill_ratio_e8: int = 10_000_000
    liquidation_penalty_e8: int = 12_500_000  # 1.25% of notional
    cost_model_version: str = "delta-direct-1"

    def validate(self) -> None:
        for name in ("perp_taker_rate_e8", "spot_taker_rate_e8",
                     "spot_buy_fee_rate_e8", "gst_rate_e8", "tds_rate_e8",
                     "floor_bps_e8", "illiquidity_step_bps_e8",
                     "maintenance_margin_e8", "liquidation_penalty_e8"):
            value = getattr(self, name)
            if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                raise DirectError("{0} must be a non-negative integer".format(name))
        if not self.cost_model_version:
            raise DirectError("cost_model_version is required")
        _int(self.min_fill_ratio_e8, "min_fill_ratio_e8", minimum=0)
        if self.min_fill_ratio_e8 > MULTIPLIER_SCALE:
            raise DirectError("min_fill_ratio_e8 must be <= 1e8")


def _int(value: object, field_name: str, minimum: Optional[int] = None) -> int:
    if isinstance(value, bool) or isinstance(value, float):
        raise DirectError("{0} must be an integer".format(field_name))
    try:
        result = int(value)
    except (TypeError, ValueError) as exc:
        raise DirectError("{0} must be an integer".format(field_name)) from exc
    if result != value:
        raise DirectError("{0} must be an integer".format(field_name))
    if minimum is not None and result < minimum:
        raise DirectError("{0} must be >= {1}".format(field_name, minimum))
    return result


def _ceil_ratio(numerator: int, denominator: int) -> int:
    if denominator <= 0:
        raise DirectError("denominator must be positive")
    if numerator < 0:
        raise DirectError("numerator must be non-negative")
    return (numerator + denominator - 1) // denominator


def _round_signed(numerator: int, denominator: int) -> int:
    if denominator <= 0:
        raise DirectError("denominator must be positive")
    return int((Decimal(numerator) / Decimal(denominator)).quantize(
        Decimal("1"), rounding=ROUND_HALF_UP))


def notional_micro_usdt(price: int, quantity: int,
                        multiplier_e8: int) -> int:
    return _ceil_ratio(price * quantity * multiplier_e8, MULTIPLIER_SCALE)


@dataclass(frozen=True)
class DirectLeg:
    instrument_symbol: str
    underlying: str
    instrument_class: str
    side: str
    quantity: int
    contract_multiplier_e8: int
    lot_size: int
    book: matcher.OrderBook
    mark_micro_usdt: int
    quote_currency: str = "USDT"
    funding_rate_e8: Optional[int] = None
    exchange: str = "DELTA_INDIA"

    def validate(self) -> None:
        if not self.instrument_symbol:
            raise DirectError("instrument symbol is required")
        if self.underlying not in universe.UNDERLYINGS:
            raise DirectError("unsupported underlying")
        if self.instrument_class not in DIRECT_CLASSES:
            raise DirectError("direct execution requires PERP, FUTURE or SPOT")
        if self.side not in ("BUY", "SELL"):
            raise DirectError("side must be BUY or SELL")
        _int(self.quantity, "quantity", minimum=1)
        _int(self.contract_multiplier_e8, "contract_multiplier_e8", minimum=1)
        _int(self.lot_size, "lot_size", minimum=1)
        _int(self.mark_micro_usdt, "mark_micro_usdt", minimum=1)
        if self.book.instrument_symbol != self.instrument_symbol:
            raise DirectError("book symbol does not match leg symbol")
        self.book.validate()
        if self.instrument_class == SPOT and self.side == "SELL":
            raise DirectError("spot entries must be long inventory")


@dataclass(frozen=True)
class DirectParent:
    parent_trade_id: str
    strategy_id: str
    regime_id: str
    leg: DirectLeg
    margin_required_micro_usdt: int
    r_contract_micro_usdt: int
    r_plan_micro_usdt: int
    stop_price_micro_usdt: int
    target_price_micro_usdt: int
    signal_key: str = ""
    exit_metadata: Mapping[str, Any] = field(default_factory=dict)
    settlement_currency: str = SETTLEMENT

    def validate(self) -> None:
        if not self.parent_trade_id or not self.strategy_id or not self.regime_id:
            raise DirectError("parent id, strategy and regime are required")
        if self.settlement_currency not in (SETTLEMENT, "INR"):
            raise DirectError("linear paper settlement must be USDT or INR")
        self.leg.validate()
        _int(self.margin_required_micro_usdt, "margin", minimum=0)
        _int(self.r_contract_micro_usdt, "r_contract", minimum=1)
        _int(self.r_plan_micro_usdt, "r_plan", minimum=1)
        _int(self.stop_price_micro_usdt, "stop price", minimum=1)
        _int(self.target_price_micro_usdt, "target price", minimum=1)
        if self.r_plan_micro_usdt > self.r_contract_micro_usdt:
            raise DirectError("R_plan must not exceed R_contract")
        if self.leg.side == "BUY":
            if self.stop_price_micro_usdt >= self.leg.mark_micro_usdt:
                raise DirectError("long stop must sit below the mark")
            if self.target_price_micro_usdt <= self.leg.mark_micro_usdt:
                raise DirectError("long target must sit above the mark")
        else:
            if self.stop_price_micro_usdt <= self.leg.mark_micro_usdt:
                raise DirectError("short stop must sit above the mark")
            if self.target_price_micro_usdt >= self.leg.mark_micro_usdt:
                raise DirectError("short target must sit below the mark")


@dataclass(frozen=True)
class DirectFill:
    leg: DirectLeg
    top_price_micro_usdt: int
    slippage_micro_usdt: int
    fill_price_micro_usdt: int
    notional_micro_usdt: int
    fee_micro_usdt: int
    gst_micro_usdt: int
    partial: bool = False
    requested_quantity: int = 0


@dataclass(frozen=True)
class DirectResult:
    parent_trade_id: str
    fill: DirectFill
    cash_delta_micro_usdt: int
    total_friction_micro_usdt: int
    cost_model_version: str


@dataclass(frozen=True)
class DirectClose:
    parent_trade_id: str
    gross_micro_usdt: int
    entry_friction_micro_usdt: int
    exit_friction_micro_usdt: int
    funding_micro_usdt: int
    tds_reserve_micro_usdt: int
    net_realized_pnl_micro_usdt: int
    closed_positions: int
    outcome: str
    r_multiple: Optional[Decimal]
    score_delta: int
    exit_reason: str


def _slippage(book: matcher.OrderBook, side: matcher.OrderSide, quantity: int,
              ltp: int, config: DirectConfig) -> int:
    matcher_config = matcher.MatcherConfig(
        floor_bps_e8=config.floor_bps_e8,
        illiquidity_step_bps_e8=config.illiquidity_step_bps_e8,
        cost_model_version=config.cost_model_version)
    return matcher.calculate_slippage(book, side, quantity, ltp, matcher_config)


def _fee(leg: DirectLeg, notional: int, config: DirectConfig) -> int:
    if leg.instrument_class == SPOT:
        rate = (config.spot_buy_fee_rate_e8 if leg.side == "BUY"
                else config.spot_taker_rate_e8)
    else:
        rate = config.perp_taker_rate_e8
    return _ceil_ratio(notional * rate, MULTIPLIER_SCALE)


def estimate_round_trip_friction(notional_atomic: int, instrument_class: str,
                                 side: str,
                                 config: Optional[DirectConfig] = None) -> int:
    """Estimate entry+exit fees, GST and one exit slippage for a linear leg.

    ``notional_atomic`` is in the instrument's atomic price unit (micro-USDT
    for USDT instruments, paise for native INR). The entry fill already carries
    its own slippage and the exit plan is anchored to that fill, so only the
    exit slippage is charged here. The result is the minimum gross P&L a trade
    must capture to break even.
    """
    cfg = config or DirectConfig()
    cfg.validate()
    if (not isinstance(notional_atomic, int)
            or isinstance(notional_atomic, bool) or notional_atomic <= 0):
        raise DirectError("notional must be a positive integer")
    if instrument_class == SPOT:
        entry_rate = (cfg.spot_buy_fee_rate_e8 if side == "BUY"
                      else cfg.spot_taker_rate_e8)
        exit_rate = (cfg.spot_buy_fee_rate_e8 if side == "SELL"
                     else cfg.spot_taker_rate_e8)
    else:
        entry_rate = cfg.perp_taker_rate_e8
        exit_rate = cfg.perp_taker_rate_e8
    entry_fee = _ceil_ratio(notional_atomic * entry_rate, MULTIPLIER_SCALE)
    exit_fee = _ceil_ratio(notional_atomic * exit_rate, MULTIPLIER_SCALE)
    gst = _ceil_ratio(
        (entry_fee + exit_fee) * cfg.gst_rate_e8, MULTIPLIER_SCALE)
    exit_slippage = _ceil_ratio(
        notional_atomic * cfg.floor_bps_e8, MULTIPLIER_SCALE)
    return entry_fee + exit_fee + gst + exit_slippage


def _build_fill(leg: DirectLeg, config: DirectConfig) -> DirectFill:
    side = matcher.OrderSide(leg.side)
    levels = leg.book.levels(side)
    top = levels[0].price_micro_usdt
    quantity = leg.quantity
    partial = False
    if config.allow_partial:
        depth = sum(level.size_contracts for level in levels)
        fillable = min(quantity, depth)
        if fillable < quantity:
            if fillable * MULTIPLIER_SCALE < config.min_fill_ratio_e8 * quantity:
                raise DirectError("insufficient depth for a viable partial fill")
            quantity = max(1, fillable)
            partial = True
            leg = replace(leg, quantity=quantity)
    slippage = _slippage(leg.book, side, quantity, leg.mark_micro_usdt, config)
    fill_price = (top + slippage if side is matcher.OrderSide.BUY
                  else max(1, top - slippage))
    notional = notional_micro_usdt(
        fill_price, quantity, leg.contract_multiplier_e8)
    fee = _fee(leg, notional, config)
    gst = _ceil_ratio(fee * config.gst_rate_e8, MULTIPLIER_SCALE)
    return DirectFill(
        leg=leg, top_price_micro_usdt=top, slippage_micro_usdt=slippage,
        fill_price_micro_usdt=fill_price, notional_micro_usdt=notional,
        fee_micro_usdt=fee, gst_micro_usdt=gst,
        partial=partial, requested_quantity=(
            leg.quantity if partial else 0))


def _now_iso() -> str:
    return dt.datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _metadata(parent: DirectParent, fill: DirectFill) -> str:
    payload: Dict[str, Any] = {
        "strategy_id": parent.strategy_id,
        "regime_id": parent.regime_id,
        "instrument_class": parent.leg.instrument_class,
        "exchange": parent.leg.exchange,
        "side": parent.leg.side,
        "contract_multiplier_e8": parent.leg.contract_multiplier_e8,
        "underlying_mark_micro_usdt": parent.leg.mark_micro_usdt,
        "entry_fee_micro_usdt": fill.fee_micro_usdt,
        "entry_gst_micro_usdt": fill.gst_micro_usdt,
        "entry_notional_micro_usdt": fill.notional_micro_usdt,
        "entry_price_micro_usdt": fill.fill_price_micro_usdt,
        "r_plan_micro_usdt": parent.r_plan_micro_usdt,
        "r_contract_micro_usdt": parent.r_contract_micro_usdt,
        "stop_price_micro_usdt": parent.stop_price_micro_usdt,
        "target_price_micro_usdt": parent.target_price_micro_usdt,
        "signal_key": parent.signal_key,
        "quote_currency": parent.leg.quote_currency,
        "funding_rate_e8": parent.leg.funding_rate_e8,
        "last_funding_at": "",
        "trailing_high_micro_usdt": fill.fill_price_micro_usdt,
        "trailing_low_micro_usdt": fill.fill_price_micro_usdt,
        "partial_fill": 1 if fill.partial else 0,
        "requested_quantity": fill.requested_quantity or parent.leg.quantity,
    }
    payload.update(dict(parent.exit_metadata))
    return json.dumps(payload, sort_keys=True)


def _inr_rate(conn: sqlite3.Connection) -> int:
    row = conn.execute(
        "SELECT config_value FROM system_config WHERE config_key ="
        " 'USDT_INR_REFERENCE_RATE_PAISE'").fetchone()
    try:
        value = int(row[0]) if row is not None else 8_850
    except (TypeError, ValueError):
        value = 8_850
    return value if value > 0 else 8_850


def _paise_to_micro(paise: int, rate: int) -> int:
    if rate <= 0:
        raise DirectError("INR reference rate must be positive")
    return int((Decimal(paise) * Decimal(1_000_000) / Decimal(rate))
               .quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _ensure_inr(conn: sqlite3.Connection, exchange: str,
                required_paise: int, rate: int) -> int:
    current = wallet.balance(conn, exchange, "INR")
    if current >= required_paise:
        return current
    shortfall = required_paise - current
    usdt_needed = int((Decimal(shortfall) * Decimal(1_000_000)
                       / Decimal(rate)).to_integral_value(
                           rounding="ROUND_CEILING"))
    wallet.convert_usdt_to_inr(
        conn, exchange, max(1, usdt_needed), rate, "native-inr-entry")
    return wallet.balance(conn, exchange, "INR")


def _sync_account_mirror(conn: sqlite3.Connection) -> None:
    wallet.sync_account_mirror(conn, _inr_rate(conn))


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


def _require_paper_account(conn: sqlite3.Connection) -> int:
    if _wallet_seeded(conn):
        rate_row = conn.execute(
            "SELECT config_value FROM system_config WHERE config_key ="
            " 'USDT_INR_REFERENCE_RATE_PAISE'").fetchone()
        try:
            rate = int(rate_row[0]) if rate_row is not None else 8_850
        except (TypeError, ValueError):
            rate = 8_850
        return wallet.cash_usdt_micro(conn, rate)
    row = conn.execute(
        "SELECT balance_micro_usdt FROM account_balances WHERE account_id ="
        " 'PAPER_TRADING_MAIN' AND currency = 'USDT'").fetchone()
    if row is None or row[0] is None:
        raise DirectError("paper account is not seeded")
    return int(row[0])


def _signal_insert(conn: sqlite3.Connection, parent: DirectParent) -> None:
    if not parent.signal_key:
        return
    conn.execute(
        "INSERT INTO signal_events (signal_key, strategy_id, exchange,"
        " underlying, candle_open_at, direction, trade_id, instrument_class,"
        " created_at) VALUES (?,?,?,?,?,?,?,?,?)",
        (parent.signal_key, parent.strategy_id, parent.leg.exchange,
         parent.leg.underlying,
         str(parent.exit_metadata.get("candle_open_at") or ""),
         str(parent.exit_metadata.get("direction") or ""),
         parent.parent_trade_id, parent.leg.instrument_class, _now_iso()))


def _plan_for_fill(parent: DirectParent, fill: DirectFill) -> DirectParent:
    """Keep stop/target on the correct side of the actual fill.

    Prices are planned from the mark before matching. Depth slippage can move a
    long fill above its target or a short fill below its target, which would
    make the position manager close it immediately as a false target. Preserve
    the planned distances but anchor them to the fill.
    """
    mark = parent.leg.mark_micro_usdt
    fill_price = fill.fill_price_micro_usdt
    stop_distance = abs(mark - parent.stop_price_micro_usdt)
    target_distance = abs(parent.target_price_micro_usdt - mark)
    if parent.leg.side == "BUY":
        stop = min(parent.stop_price_micro_usdt, fill_price - stop_distance)
        target = max(parent.target_price_micro_usdt,
                     fill_price + target_distance)
        stop = max(1, stop)
    else:
        stop = max(parent.stop_price_micro_usdt, fill_price + stop_distance)
        target = min(parent.target_price_micro_usdt,
                     max(1, fill_price - target_distance))
    if (stop == parent.stop_price_micro_usdt
            and target == parent.target_price_micro_usdt):
        return parent
    return replace(parent, stop_price_micro_usdt=stop,
                   target_price_micro_usdt=target)


def _execute_inr(conn: sqlite3.Connection, parent: DirectParent,
                 config: DirectConfig, fill: DirectFill) -> DirectResult:
    """Native INR spot entry: paise notional, INR wallet debit."""
    leg = parent.leg
    notional = fill.notional_micro_usdt  # paise in the INR branch
    friction = fill.fee_micro_usdt + fill.gst_micro_usdt
    rate = _inr_rate(conn)
    conn.execute("BEGIN IMMEDIATE")
    try:
        if conn.execute(
                "SELECT 1 FROM orders WHERE trade_id = ? LIMIT 1",
                (parent.parent_trade_id,)).fetchone() is not None:
            raise DirectError("parent_trade_id already exists")
        if parent.signal_key and conn.execute(
                "SELECT 1 FROM signal_events WHERE signal_key = ? LIMIT 1",
                (parent.signal_key,)).fetchone() is not None:
            raise DirectError("signal event already executed")
        required = notional + friction
        available = _ensure_inr(conn, leg.exchange, required, rate)
        if available < required:
            raise DirectError("INR wallet is insufficient for this entry")
        order_id = "{0}-O0".format(parent.parent_trade_id)
        position_ref = "{0}-P0".format(parent.parent_trade_id)
        metadata = json.loads(_metadata(parent, fill))
        metadata.update({
            "settlement_currency": "INR",
            "entry_price_paise": fill.fill_price_micro_usdt,
            "entry_notional_paise": notional,
            "entry_fee_paise": fill.fee_micro_usdt,
            "entry_gst_paise": fill.gst_micro_usdt,
            "r_plan_paise": parent.r_plan_micro_usdt,
            "inr_rate_paise": rate,
        })
        conn.execute(
            "INSERT INTO orders (order_id, trade_id, exchange,"
            " instrument_symbol, underlying, side, quantity,"
            " limit_price_micro_usdt, fill_price_micro_usdt,"
            " premium_micro_usdt, status, cost_model_version)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (order_id, parent.parent_trade_id, leg.exchange,
             leg.instrument_symbol, leg.underlying, leg.side, leg.quantity,
             fill.fill_price_micro_usdt, fill.fill_price_micro_usdt, 0,
             "PARTIALLY_FILLED" if fill.partial else "FILLED",
             config.cost_model_version))
        btc_satoshi = (
            _round_signed(leg.quantity * leg.contract_multiplier_e8,
                          MULTIPLIER_SCALE) if leg.underlying == "BTC" else None)
        conn.execute(
            "INSERT INTO positions (reference, trade_id, exchange,"
            " instrument_symbol, underlying, instrument_type,"
            " settlement_currency, strike_price_micro_usdt,"
            " contract_multiplier, lot_size, btc_quantity_satoshi,"
            " base_quantity_units, base_scale, status, quantity,"
            " entry_price_paise, entry_price_micro_usdt, premium_micro_usdt,"
            " fees_micro_usdt, funding_micro_usdt, metadata_json)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (position_ref, parent.parent_trade_id, leg.exchange,
             leg.instrument_symbol, leg.underlying, leg.instrument_class,
             "INR", None, leg.contract_multiplier_e8, leg.lot_size,
             btc_satoshi, btc_satoshi, 100_000_000, "OPEN", leg.quantity,
             fill.fill_price_micro_usdt, None, None,
             _paise_to_micro(friction, rate), 0,
             json.dumps(metadata, sort_keys=True)))
        conn.execute(
            "INSERT INTO trade_risk (trade_id, margin_requirement_micro_usdt,"
            " r_contract_micro_usdt, created_at) VALUES (?,?,?,?)",
            (parent.parent_trade_id, parent.margin_required_micro_usdt,
             parent.r_contract_micro_usdt, _now_iso()))
        _signal_insert(conn, parent)
        wallet.post(conn, leg.exchange, "INR", "SPOT_COST", -notional,
                    parent.parent_trade_id)
        wallet.post(conn, leg.exchange, "INR", "ENTRY_FEE", -friction,
                    parent.parent_trade_id)
        _sync_account_mirror(conn)
        conn.execute("COMMIT")
    except DirectError:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    return DirectResult(
        parent_trade_id=parent.parent_trade_id, fill=fill,
        cash_delta_micro_usdt=-(notional + friction),
        total_friction_micro_usdt=friction,
        cost_model_version=config.cost_model_version)


def execute_direct(conn: sqlite3.Connection, parent: DirectParent,
                   config: Optional[DirectConfig] = None) -> DirectResult:
    """Fill one linear parent atomically and write its paper position."""
    cfg = config or DirectConfig()
    cfg.validate()
    parent.validate()
    fill = _build_fill(parent.leg, cfg)
    parent = _plan_for_fill(parent, fill)
    if parent.settlement_currency == "INR":
        return _execute_inr(conn, parent, cfg, fill)
    leg = parent.leg
    friction = fill.fee_micro_usdt + fill.gst_micro_usdt

    conn.execute("BEGIN IMMEDIATE")
    try:
        cash = _require_paper_account(conn)
        if conn.execute(
                "SELECT 1 FROM orders WHERE trade_id = ? LIMIT 1",
                (parent.parent_trade_id,)).fetchone() is not None:
            raise DirectError("parent_trade_id already exists")
        if parent.signal_key and conn.execute(
                "SELECT 1 FROM signal_events WHERE signal_key = ? LIMIT 1",
                (parent.signal_key,)).fetchone() is not None:
            raise DirectError("signal event already executed")
        cash_delta = -friction
        if leg.instrument_class == SPOT:
            cash_delta -= fill.notional_micro_usdt
        if cash + cash_delta < 0:
            raise DirectError("paper cash is insufficient for this entry")
        order_id = "{0}-O0".format(parent.parent_trade_id)
        position_ref = "{0}-P0".format(parent.parent_trade_id)
        conn.execute(
            "INSERT INTO orders (order_id, trade_id, exchange,"
            " instrument_symbol, underlying, side, quantity,"
            " limit_price_micro_usdt, fill_price_micro_usdt,"
            " premium_micro_usdt, status, cost_model_version)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (order_id, parent.parent_trade_id, leg.exchange,
             leg.instrument_symbol, leg.underlying, leg.side, leg.quantity,
             fill.fill_price_micro_usdt, fill.fill_price_micro_usdt,
             fill.notional_micro_usdt,
             "PARTIALLY_FILLED" if fill.partial else "FILLED",
             cfg.cost_model_version))
        btc_satoshi = (
            _round_signed(leg.quantity * leg.contract_multiplier_e8,
                          MULTIPLIER_SCALE) if leg.underlying == "BTC" else None)
        conn.execute(
            "INSERT INTO positions (reference, trade_id, exchange,"
            " instrument_symbol, underlying, instrument_type,"
            " settlement_currency, strike_price_micro_usdt,"
            " contract_multiplier, lot_size, btc_quantity_satoshi,"
            " base_quantity_units, base_scale, status, quantity,"
            " entry_price_micro_usdt, premium_micro_usdt, fees_micro_usdt,"
            " funding_micro_usdt, metadata_json)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (position_ref, parent.parent_trade_id, leg.exchange,
             leg.instrument_symbol, leg.underlying, leg.instrument_class,
             SETTLEMENT, None, leg.contract_multiplier_e8, leg.lot_size,
             btc_satoshi, btc_satoshi, 100_000_000, "OPEN", leg.quantity,
             fill.fill_price_micro_usdt, 0, fill.fee_micro_usdt, 0,
             _metadata(parent, fill)))
        conn.execute(
            "INSERT INTO trade_risk (trade_id, margin_requirement_micro_usdt,"
            " r_contract_micro_usdt, created_at) VALUES (?,?,?,?)",
            (parent.parent_trade_id, parent.margin_required_micro_usdt,
             parent.r_contract_micro_usdt, _now_iso()))
        _signal_insert(conn, parent)
        if cash_delta != 0:
            conn.execute(
                "UPDATE account_balances SET balance_micro_usdt ="
                " balance_micro_usdt + ?, updated_at = ?"
                " WHERE account_id = 'PAPER_TRADING_MAIN' AND currency = 'USDT'",
                (cash_delta, _now_iso()))
        if leg.instrument_class == SPOT:
            _post_wallet(conn, leg.exchange, "SPOT_COST",
                         -fill.notional_micro_usdt, parent.parent_trade_id)
        _post_wallet(conn, leg.exchange, "ENTRY_FEE", -friction,
                     parent.parent_trade_id)
        conn.execute("COMMIT")
    except DirectError:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    except sqlite3.IntegrityError as exc:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise DirectError("duplicate paper order, signal or position") from exc
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    return DirectResult(
        parent_trade_id=parent.parent_trade_id, fill=fill,
        cash_delta_micro_usdt=cash_delta,
        total_friction_micro_usdt=friction,
        cost_model_version=cfg.cost_model_version)


def _settle_inr(conn: sqlite3.Connection, parent_trade_id: str,
                exit_price_paise: int, config: DirectConfig,
                exit_reason: str, stamp: str) -> DirectClose:
    rate = _inr_rate(conn)
    conn.execute("BEGIN IMMEDIATE")
    try:
        rows = conn.execute(
            "SELECT id, reference, quantity, contract_multiplier,"
            " entry_price_paise, metadata_json, fees_micro_usdt,"
            " funding_micro_usdt, underlying, instrument_type,"
            " instrument_symbol FROM positions WHERE trade_id = ?"
            " AND status <> 'CLOSED' ORDER BY id",
            (parent_trade_id,)).fetchall()
        if len(rows) != 1:
            raise DirectError("INR spot parent must hold exactly one leg")
        row = rows[0]
        quantity = _int(row[2], "quantity", minimum=1)
        multiplier = _int(row[3], "multiplier", minimum=1)
        entry = _int(row[4], "entry paise", minimum=1)
        metadata = json.loads(row[5] or "{}")
        side = metadata.get("side")
        if side != "BUY":
            raise DirectError("INR spot is long inventory only")
        strategy_id = metadata.get("strategy_id")
        regime_id = metadata.get("regime_id")
        if not strategy_id or not regime_id:
            raise DirectError("INR position metadata incomplete")
        entry_fee = _int(metadata.get("entry_fee_paise", 0), "entry fee", 0)
        entry_gst = _int(metadata.get("entry_gst_paise", 0), "entry GST", 0)
        r_plan_paise = _int(metadata.get("r_plan_paise", 0), "R_plan", 1)
        exit_notional = _ceil_ratio(exit_price_paise * quantity * multiplier,
                                    MULTIPLIER_SCALE)
        gross_paise = _round_signed(
            (exit_price_paise - entry) * quantity * multiplier,
            MULTIPLIER_SCALE)
        exit_fee = _ceil_ratio(
            exit_notional * config.spot_taker_rate_e8, MULTIPLIER_SCALE)
        exit_gst = _ceil_ratio(
            exit_fee * config.gst_rate_e8, MULTIPLIER_SCALE)
        tds = (_ceil_ratio(gross_paise * config.tds_rate_e8, MULTIPLIER_SCALE)
               if gross_paise > 0 else 0)
        net_paise = (gross_paise - entry_fee - entry_gst - exit_fee
                     - exit_gst - tds)
        net_micro = _paise_to_micro(net_paise, rate)
        gross_micro = _paise_to_micro(gross_paise, rate)
        fees_micro = _paise_to_micro(entry_fee + entry_gst + exit_fee
                                     + exit_gst, rate)
        r_plan_micro = max(1, _paise_to_micro(r_plan_paise, rate))
        conn.execute(
            "UPDATE positions SET status='CLOSED', exit_price_paise=?,"
            " closed_at=?, pnl_micro_usdt=? WHERE id=?",
            (exit_price_paise, stamp, net_micro, row[0]))
        if tds > 0:
            conn.execute(
                "INSERT INTO tax_reserve_entries (trade_id, currency,"
                " amount_paise, rate_e8, basis) VALUES (?,?,?,?,?)",
                (parent_trade_id, "INR", tds, config.tds_rate_e8, "TDS_194S"))
        wallet.post(conn, str(metadata.get("exchange") or "DELTA_INDIA"),
                    "INR", "SPOT_PROCEEDS", exit_notional, parent_trade_id)
        wallet.post(conn, str(metadata.get("exchange") or "DELTA_INDIA"),
                    "INR", "EXIT_FEE", -(exit_fee + exit_gst),
                    parent_trade_id)
        wallet.post(conn, str(metadata.get("exchange") or "DELTA_INDIA"),
                    "INR", "TDS_RESERVE", -tds, parent_trade_id)
        _sync_account_mirror(conn)
        conn.execute(
            "INSERT INTO exit_events (trade_id, exit_reason,"
            " exit_price_micro_usdt, net_pnl_micro_usdt, metadata_json,"
            " created_at) VALUES (?,?,?,?,?,?)",
            (parent_trade_id, exit_reason,
             _paise_to_micro(exit_price_paise, rate), net_micro,
             json.dumps({"settlement_currency": "INR",
                         "exit_price_paise": exit_price_paise,
                         "gross_paise": gross_paise,
                         "entry_fee_paise": entry_fee,
                         "exit_fee_paise": exit_fee,
                         "tds_paise": tds,
                         "net_paise": net_paise,
                         "inr_rate_paise": rate}, sort_keys=True), stamp))
        outcome = scorecard.apply_trade_locked(
            conn, parent_trade_id, strategy_id, regime_id, net_micro,
            r_plan_micro)
        try:
            learning.record_outcome(
                conn, parent_trade_id, strategy_id, str(row[10]),
                str(metadata.get("exchange") or "DELTA_INDIA"), "LONG",
                regime_id, outcome.outcome.value, gross_micro, net_micro,
                fees_micro, 0, stamp, "5m")
        except Exception as exc:
            logbook.log_exception(
                "learning", "direct outcome was not recorded", exc,
                {"trade_id": parent_trade_id})
        conn.execute("COMMIT")
    except DirectError:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    return DirectClose(
        parent_trade_id=parent_trade_id, gross_micro_usdt=gross_micro,
        entry_friction_micro_usdt=_paise_to_micro(entry_fee + entry_gst, rate),
        exit_friction_micro_usdt=_paise_to_micro(exit_fee + exit_gst, rate),
        funding_micro_usdt=0, tds_reserve_micro_usdt=_paise_to_micro(tds, rate),
        net_realized_pnl_micro_usdt=net_micro, closed_positions=1,
        outcome=outcome.outcome.value, r_multiple=outcome.r_multiple,
        score_delta=outcome.score_delta, exit_reason=exit_reason)


def settle_direct(conn: sqlite3.Connection, parent_trade_id: str,
                  exit_price_micro_usdt: int,
                  config: Optional[DirectConfig] = None,
                  exit_reason: str = "MANUAL",
                  now: Optional[dt.datetime] = None) -> DirectClose:
    """Close one linear parent, credit cash and score it exactly once."""
    cfg = config or DirectConfig()
    cfg.validate()
    if not parent_trade_id:
        raise DirectError("parent_trade_id is required")
    exit_price = _int(exit_price_micro_usdt, "exit price", minimum=1)
    stamp = (now or dt.datetime.now(UTC)).astimezone(UTC).strftime(
        "%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
    first = conn.execute(
        "SELECT settlement_currency FROM positions WHERE trade_id = ?"
        " AND status <> 'CLOSED' ORDER BY id LIMIT 1",
        (parent_trade_id,)).fetchone()
    if first is not None and str(first[0]) == "INR":
        return _settle_inr(conn, parent_trade_id, exit_price, cfg,
                           exit_reason, stamp)

    conn.execute("BEGIN IMMEDIATE")
    try:
        _require_paper_account(conn)
        rows = conn.execute(
            "SELECT id, reference, quantity, contract_multiplier,"
            " entry_price_micro_usdt, metadata_json, fees_micro_usdt,"
            " funding_micro_usdt, underlying, instrument_type,"
            " instrument_symbol"
            " FROM positions WHERE trade_id = ? AND status <> 'CLOSED'"
            " ORDER BY id", (parent_trade_id,)).fetchall()
        if not rows:
            raise DirectError("no open positions for parent")
        if len(rows) != 1:
            raise DirectError("direct parent must hold exactly one leg")
        row = rows[0]
        quantity = _int(row[2], "quantity", minimum=1)
        multiplier_e8 = _int(row[3], "contract multiplier", minimum=1)
        entry = _int(row[4], "entry price", minimum=1)
        metadata = json.loads(row[5] or "{}")
        side = metadata.get("side")
        if side not in ("BUY", "SELL"):
            raise DirectError("position metadata has no valid side")
        klass = metadata.get("instrument_class")
        if klass not in DIRECT_CLASSES:
            raise DirectError("position is not a direct instrument")
        strategy_id = metadata.get("strategy_id")
        regime_id = metadata.get("regime_id")
        if not isinstance(strategy_id, str) or not strategy_id:
            raise DirectError("position metadata has no strategy_id")
        if not isinstance(regime_id, str) or not regime_id:
            raise DirectError("position metadata has no regime_id")
        entry_fee = _int(metadata.get("entry_fee_micro_usdt", 0),
                         "entry fee", minimum=0)
        entry_gst = _int(metadata.get("entry_gst_micro_usdt", 0),
                         "entry GST", minimum=0)
        funding = int(row[7] or 0)
        entry_notional = _int(metadata.get("entry_notional_micro_usdt", 0),
                              "entry notional", minimum=0)
        r_plan = _int(metadata.get("r_plan_micro_usdt", 0),
                      "R_plan", minimum=1)
        exit_notional = notional_micro_usdt(exit_price, quantity, multiplier_e8)
        sign = 1 if side == "BUY" else -1
        if klass == SPOT:
            gross = _round_signed(
                (exit_price - entry) * quantity * multiplier_e8,
                MULTIPLIER_SCALE)
            cash_credit = exit_notional
        else:
            gross = _round_signed(
                sign * (exit_price - entry) * quantity * multiplier_e8,
                MULTIPLIER_SCALE)
            cash_credit = gross
        exit_fee = _ceil_ratio(exit_notional * (
            cfg.spot_taker_rate_e8 if klass == SPOT
            else cfg.perp_taker_rate_e8), MULTIPLIER_SCALE)
        exit_gst = _ceil_ratio(exit_fee * cfg.gst_rate_e8, MULTIPLIER_SCALE)
        liquidation_penalty = (
            _ceil_ratio(exit_notional * cfg.liquidation_penalty_e8,
                        MULTIPLIER_SCALE)
            if exit_reason == "LIQUIDATION" else 0)
        tds = (_ceil_ratio(gross * cfg.tds_rate_e8, MULTIPLIER_SCALE)
               if gross > 0 else 0)
        net = (gross - entry_fee - entry_gst - exit_fee - exit_gst
               - liquidation_penalty - funding - tds)
        cash_delta = (cash_credit - exit_fee - exit_gst
                      - liquidation_penalty - funding - tds)
        conn.execute(
            "UPDATE positions SET status='CLOSED', exit_price_micro_usdt=?,"
            " closed_at=?, pnl_micro_usdt=? WHERE id=?",
            (exit_price, stamp, net, row[0]))
        if tds > 0:
            conn.execute(
                "INSERT INTO tax_reserve_entries"
                " (trade_id, currency, amount_micro_usdt, rate_e8, basis)"
                " VALUES (?,?,?,?,?)",
                (parent_trade_id, SETTLEMENT, tds, cfg.tds_rate_e8, "TDS_194S"))
        conn.execute(
            "UPDATE account_balances SET balance_micro_usdt ="
            " balance_micro_usdt + ?, updated_at = ?"
            " WHERE account_id = 'PAPER_TRADING_MAIN' AND currency = 'USDT'",
            (cash_delta, stamp))
        exchange_name = str(metadata.get("exchange") or "DELTA_INDIA")
        if klass == SPOT:
            _post_wallet(conn, exchange_name, "SPOT_PROCEEDS",
                         exit_notional, parent_trade_id)
        else:
            _post_wallet(conn, exchange_name, "REALISED_PNL", gross,
                         parent_trade_id)
        _post_wallet(conn, exchange_name, "EXIT_FEE",
                     -(exit_fee + exit_gst + liquidation_penalty),
                     parent_trade_id)
        _post_wallet(conn, exchange_name, "FUNDING", -funding, parent_trade_id)
        _post_wallet(conn, exchange_name, "TDS_RESERVE", -tds, parent_trade_id)
        conn.execute(
            "INSERT INTO exit_events (trade_id, exit_reason,"
            " exit_price_micro_usdt, net_pnl_micro_usdt, metadata_json,"
            " created_at) VALUES (?,?,?,?,?,?)",
            (parent_trade_id, exit_reason, exit_price, net,
             json.dumps({"instrument_class": klass, "side": side,
                         "funding_micro_usdt": funding,
                         "entry_notional_micro_usdt": entry_notional,
                         "exit_notional_micro_usdt": exit_notional},
                        sort_keys=True), stamp))
        outcome = scorecard.apply_trade_locked(
            conn, parent_trade_id, strategy_id, regime_id, net, r_plan)
        try:
            learning.record_outcome(
                conn, parent_trade_id, strategy_id, str(row[10]),
                str(metadata.get("exchange") or "DELTA_INDIA"),
                "LONG" if side == "BUY" else "SHORT", regime_id,
                outcome.outcome.value, gross, net,
                entry_fee + entry_gst + exit_fee + exit_gst, funding,
                stamp, "5m")
        except Exception as exc:
            logbook.log_exception(
                "learning", "direct outcome was not recorded", exc,
                {"trade_id": parent_trade_id})
        conn.execute("COMMIT")
    except DirectError:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    except sqlite3.IntegrityError as exc:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise DirectError("could not close parent positions") from exc
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    return DirectClose(
        parent_trade_id=parent_trade_id, gross_micro_usdt=gross,
        entry_friction_micro_usdt=entry_fee + entry_gst,
        exit_friction_micro_usdt=exit_fee + exit_gst + liquidation_penalty,
        funding_micro_usdt=funding, tds_reserve_micro_usdt=tds,
        net_realized_pnl_micro_usdt=net, closed_positions=1,
        outcome=outcome.outcome.value, r_multiple=outcome.r_multiple,
        score_delta=outcome.score_delta, exit_reason=exit_reason)


def _funding_stamp(now: dt.datetime) -> Optional[dt.datetime]:
    """Most recent funding boundary at or before ``now``."""
    candidates = []
    for day_offset in (0, -1):
        day = (now + dt.timedelta(days=day_offset)).date()
        for hour in FUNDING_HOURS_UTC:
            candidate = dt.datetime(
                day.year, day.month, day.day, hour, tzinfo=UTC)
            if candidate <= now:
                candidates.append(candidate)
    return max(candidates) if candidates else None


def accrue_funding(conn: sqlite3.Connection, tickers: Mapping[str, Any],
                   now: Optional[dt.datetime] = None) -> int:
    """Accrue one funding cycle per open perpetual parent.

    Positive funding is paid by longs and received by shorts. The amount is
    stored on the position and settled once at close, so it is never
    double-counted. Missing public funding data skips the cycle instead of
    inventing a rate.
    """
    current = (now or dt.datetime.now(UTC)).astimezone(UTC)
    boundary = _funding_stamp(current)
    if boundary is None:
        return 0
    rows = conn.execute(
        "SELECT id, trade_id, instrument_symbol, entry_price_micro_usdt,"
        " quantity, contract_multiplier, funding_micro_usdt, metadata_json"
        " FROM positions WHERE status <> 'CLOSED' AND instrument_type = 'PERP'"
        " ORDER BY id").fetchall()
    accrued = 0
    for row in rows:
        try:
            metadata = json.loads(row[7] or "{}")
            side = metadata.get("side")
            if side not in ("BUY", "SELL"):
                continue
            last = metadata.get("last_funding_at") or ""
            if last:
                last_at = dt.datetime.fromisoformat(
                    str(last).replace("Z", "+00:00"))
                if last_at.tzinfo is None:
                    last_at = last_at.replace(tzinfo=UTC)
                if last_at >= boundary:
                    continue
            ticker = tickers.get(row[2])
            rate = getattr(ticker, "funding_rate_e8", None)
            if not isinstance(rate, int):
                continue
            mark = getattr(ticker, "mark_price_micro_usdt", 0) or int(row[3])
            notional = notional_micro_usdt(
                int(mark), int(row[4]), int(row[5]))
            magnitude = _ceil_ratio(notional * abs(rate), MULTIPLIER_SCALE)
            sign = 1 if side == "BUY" else -1
            amount = sign * magnitude * (1 if rate >= 0 else -1)
            metadata["last_funding_at"] = boundary.strftime(
                "%Y-%m-%dT%H:%M:%S.000Z")
            conn.execute(
                "UPDATE positions SET funding_micro_usdt ="
                " funding_micro_usdt + ?, metadata_json = ? WHERE id = ?",
                (amount, json.dumps(metadata, sort_keys=True), row[0]))
            conn.execute(
                "INSERT OR IGNORE INTO funding_payments (trade_id,"
                " instrument_symbol, funding_at, funding_rate_e8,"
                " amount_micro_usdt) VALUES (?,?,?,?,?)",
                (row[1], row[2],
                 boundary.strftime("%Y-%m-%dT%H:%M:%S.000Z"), rate, amount))
            accrued += 1
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            logbook.log_exception(
                "funding", "funding accrual skipped for malformed row", exc)
            continue
    return accrued


__all__ = [
    "UTC", "MULTIPLIER_SCALE", "SETTLEMENT", "PERP", "SPOT",
    "DIRECT_CLASSES", "FUNDING_HOURS_UTC", "DirectError", "DirectConfig",
    "DirectLeg", "DirectParent", "DirectFill", "DirectResult", "DirectClose",
    "notional_micro_usdt", "execute_direct", "settle_direct", "accrue_funding",
]
