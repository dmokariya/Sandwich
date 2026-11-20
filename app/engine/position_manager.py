"""Continuous automatic position management.

The entry scanner is not the owner of an open position. This module runs on
every lifecycle sweep and closes positions on their own rules:

* stop-loss;
* profit target;
* trailing stop (where the strategy authorises it);
* maximum holding duration;
* expiry proximity and expiry settlement;
* forced risk-off exit.

It works for options (premium marks) and for linear instruments (price marks)
without applying option payoff assumptions to spot or perpetual positions.
Every close is one transaction, one ``score_events`` row and one ``exit_events``
row. A position cannot be scored twice because the settlement path only selects
rows whose status is not ``CLOSED``.
"""
from __future__ import annotations

import datetime as dt
import json
import sqlite3
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from app import logbook
from app.domain import strategies
from app.engine import direct, horology, matcher

UTC = dt.timezone.utc
MULTIPLIER_SCALE = 100_000_000
EXPIRY_BUFFER = dt.timedelta(minutes=15)
DIRECT_CLASSES = ("PERP", "FUTURE", "SPOT")

STOP = "STOP_LOSS"
TARGET = "PROFIT_TARGET"
TRAIL = "TRAILING_STOP"
TIME_STOP = "TIME_STOP"
EXPIRY = "EXPIRY_SETTLEMENT"
EXPIRY_PROXIMITY = "EXPIRY_PROXIMITY_EXIT"
RISK_OFF = "RISK_OFF_EXIT"
LIQUIDATION = "LIQUIDATION"
MANUAL = "MANUAL"


@dataclass(frozen=True)
class ManagedExit:
    trade_id: str
    strategy_id: str
    regime_id: str
    reason: str
    exit_price_micro_usdt: int
    net_pnl_micro_usdt: int
    outcome: str
    r_multiple: Optional[Decimal]
    score_delta: int


@dataclass(frozen=True)
class PositionSnapshot:
    trade_id: str
    strategy_id: str
    regime_id: str
    instrument_class: str
    underlying: str
    opened_at: dt.datetime
    expiry_at: Optional[dt.datetime]
    entry_mark: int
    exit_price: int
    gross_micro_usdt: int
    gain_micro_usdt: int
    r_contract_micro_usdt: int
    stop_amount_micro_usdt: int
    target_amount_micro_usdt: int
    stop_price: Optional[int]
    target_price: Optional[int]
    trail_arm: int
    trail_distance: int
    trail_enabled: bool
    liquidation_price: Optional[int]
    side: str
    quantity: int
    multiplier_e8: int
    single_leg: bool
    metadata: Mapping[str, Any]


def _utc(value: dt.datetime) -> dt.datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _parse(value: object) -> Optional[dt.datetime]:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return _utc(parsed)


def _notional(price: int, quantity: int, multiplier_e8: int) -> int:
    return (price * quantity * multiplier_e8 + MULTIPLIER_SCALE - 1) // MULTIPLIER_SCALE


def _round_signed(numerator: int) -> int:
    return int((Decimal(numerator) / Decimal(MULTIPLIER_SCALE)).quantize(
        Decimal("1"), rounding=ROUND_HALF_UP))


def _quote(book: Optional[matcher.OrderBook], ticker: Any,
           side: str) -> Optional[int]:
    """Executable exit price: sell into the bid, buy back from the ask."""
    if book is not None:
        try:
            book.validate()
        except matcher.MatcherError:
            book = None
    if book is not None:
        if side == "BUY":
            return max(level.price_micro_usdt for level in book.bids)
        return min(level.price_micro_usdt for level in book.asks)
    if ticker is None:
        return None
    if side == "BUY":
        return ticker.best_bid_micro_usdt or ticker.mark_price_micro_usdt
    return ticker.best_ask_micro_usdt or ticker.mark_price_micro_usdt


def _intrinsic(strike: int, option_type: str, underlying_mark: int) -> int:
    if option_type == "CALL":
        return max(0, underlying_mark - strike)
    return max(0, strike - underlying_mark)


def _load(conn: sqlite3.Connection) -> Dict[str, List[sqlite3.Row]]:
    rows = conn.execute(
        "SELECT id, reference, trade_id, instrument_symbol, underlying,"
        " instrument_type, quantity, entry_price_micro_usdt, metadata_json,"
        " opened_at, fees_micro_usdt, funding_micro_usdt, contract_multiplier,"
        " strike_price_micro_usdt, settlement_currency, entry_price_paise"
        " FROM positions WHERE status <> 'CLOSED'"
        " ORDER BY trade_id, id").fetchall()
    grouped: Dict[str, List[sqlite3.Row]] = {}
    for row in rows:
        grouped.setdefault(row[2], []).append(row)
    return grouped


def _risk_contract(conn: sqlite3.Connection, trade_id: str,
                   metadata: Optional[Mapping[str, Any]] = None) -> int:
    row = conn.execute(
        "SELECT r_contract_micro_usdt FROM trade_risk WHERE trade_id = ?",
        (trade_id,)).fetchone()
    if row is not None and row[0] and int(row[0]) > 0:
        return int(row[0])
    # Restart/legacy recovery: a position that predates the trade_risk row can
    # still be managed from its own planned risk. Missing both fails closed.
    for key in ("r_contract_micro_usdt", "r_plan_micro_usdt"):
        value = (metadata or {}).get(key)
        if isinstance(value, int) and not isinstance(value, bool) and value > 0:
            return int(value)
    raise ValueError("trade risk missing")


def _inr_rate(conn: sqlite3.Connection) -> int:
    row = conn.execute(
        "SELECT config_value FROM system_config WHERE config_key ="
        " 'USDT_INR_REFERENCE_RATE_PAISE'").fetchone()
    try:
        value = int(row[0]) if row is not None else 8_850
    except (TypeError, ValueError):
        value = 8_850
    return value if value > 0 else 8_850


def _inr_quote(book: Optional[matcher.OrderBook], ticker: Any,
               side: str) -> Optional[int]:
    """Executable price in paise from Delta's INR micro candles/tickers."""
    if book is not None:
        try:
            book.validate()
        except matcher.MatcherError:
            book = None
    if book is not None:
        price = (max(level.price_micro_usdt for level in book.bids)
                 if side == "BUY"
                 else min(level.price_micro_usdt for level in book.asks))
    elif ticker is not None:
        price = (ticker.best_bid_micro_usdt if side == "BUY"
                 else ticker.best_ask_micro_usdt) or ticker.mark_price_micro_usdt
    else:
        return None
    return max(1, int(price) // 10_000)


def _snapshot(conn: sqlite3.Connection, trade_id: str,
              rows: Sequence[sqlite3.Row], tickers: Mapping[str, Any],
              books: Mapping[str, matcher.OrderBook],
              underlying_marks: Optional[Mapping[str, int]] = None,
              now: Optional[dt.datetime] = None
              ) -> Optional[PositionSnapshot]:
    first = rows[0]
    instrument_type = str(first[5] or "")
    klass = "OPTION" if instrument_type in ("CALL", "PUT") else instrument_type
    if klass not in ("OPTION",) + DIRECT_CLASSES:
        return None
    metadata = json.loads(first[8] or "{}")
    side = metadata.get("side")
    strategy_id = metadata.get("strategy_id")
    regime_id = metadata.get("regime_id")
    if side not in ("BUY", "SELL") or not strategy_id or not regime_id:
        return None
    spec = strategies.get_strategy(strategy_id)
    opened = _parse(first[9])
    if opened is None:
        return None
    expiry = _parse(metadata.get("expiry_at"))
    if klass == "OPTION" and expiry is None:
        row = conn.execute(
            "SELECT expiry_at FROM instruments WHERE instrument_symbol = ?",
            (first[3],)).fetchone()
        expiry = _parse(row[0]) if row is not None else None
    if klass == "OPTION" and expiry is None:
        return None

    settlement = str(first[14] or "USDT")
    native_inr = (klass == "SPOT" and settlement == "INR")
    inr_rate = _inr_rate(conn) if native_inr else 0
    gross = 0
    exit_prices: List[int] = []
    for row in rows:
        leg_meta = json.loads(row[8] or "{}")
        leg_side = leg_meta.get("side")
        quantity = int(row[6])
        multiplier = int(row[12] or 0)
        entry = int(row[15] or 0) if native_inr else int(row[7] or 0)
        if multiplier <= 0 or entry <= 0:
            return None
        ticker = tickers.get(row[3])
        book = books.get(row[3])
        expired_option = (klass == "OPTION" and expiry is not None
                          and _utc(now or dt.datetime.now(UTC)) >= expiry)
        if ticker is None and book is None and not expired_option:
            return None
        if klass == "OPTION" and expiry is not None and _utc(
                now or dt.datetime.now(UTC)) >= expiry:
            mark = None
            if underlying_marks:
                mark = underlying_marks.get(str(row[4]))
            if mark is None:
                mark = int(leg_meta.get("underlying_mark_micro_usdt") or 0)
            if mark > 0:
                price = max(1, _intrinsic(
                    int(row[13] or 0), str(row[5]), mark))
            else:
                price = max(1, int(ticker.mark_price_micro_usdt)
                            if ticker is not None else entry)
        else:
            price = (_inr_quote(book, ticker, str(leg_side))
                     if native_inr else _quote(book, ticker, str(leg_side)))
        if price is None or price <= 0:
            return None
        exit_prices.append(price)
        sign = 1 if leg_side == "BUY" else -1
        gross += _round_signed(
            sign * (price - entry) * quantity * multiplier)
    exit_price = exit_prices[0] if exit_prices else 0
    r_contract = _risk_contract(conn, trade_id, metadata)
    if native_inr and inr_rate > 0:
        r_contract = max(
            1, int((Decimal(r_contract) * Decimal(inr_rate)
                    / Decimal(1_000_000)).quantize(Decimal("1"))))
    policy = spec.exit_policy
    stop_amount = int((Decimal(r_contract) * policy.stop_fraction).to_integral_value(
        rounding=ROUND_HALF_UP))
    target_amount = int((Decimal(r_contract) * policy.target_fraction).to_integral_value(
        rounding=ROUND_HALF_UP))
    stop_price = metadata.get("stop_price_micro_usdt")
    target_price = metadata.get("target_price_micro_usdt")
    return PositionSnapshot(
        trade_id=trade_id, strategy_id=strategy_id, regime_id=regime_id,
        instrument_class=klass, underlying=str(first[4]), opened_at=opened,
        expiry_at=expiry,
        entry_mark=(int(first[15] or 1) if native_inr
                    else int(metadata.get("entry_price_micro_usdt")
                             or first[7] or 1)),
        exit_price=exit_price, gross_micro_usdt=gross,
        gain_micro_usdt=gross, r_contract_micro_usdt=r_contract,
        stop_amount_micro_usdt=max(1, stop_amount),
        target_amount_micro_usdt=max(1, target_amount),
        stop_price=None if stop_price is None else int(stop_price),
        target_price=None if target_price is None else int(target_price),
        trail_arm=int((Decimal(r_contract) * policy.trail_arm_fraction)
                      .to_integral_value(rounding=ROUND_HALF_UP)),
        trail_distance=int((Decimal(r_contract) * policy.trail_distance_fraction)
                           .to_integral_value(rounding=ROUND_HALF_UP)),
        trail_enabled=bool(policy.trail_enabled),
        liquidation_price=(
            int(metadata["liquidation_price_micro_usdt"])
            if metadata.get("liquidation_price_micro_usdt") else None),
        side=str(side),
        quantity=int(first[6]),
        multiplier_e8=int(first[12] or 1),
        single_leg=len(rows) == 1,
        metadata=metadata)


def decide(snapshot: PositionSnapshot, now: dt.datetime,
           risk_off: bool = False) -> Optional[str]:
    """Return the exit reason for one parent, or ``None`` to keep it open."""
    current = _utc(now)
    spec = strategies.get_strategy(snapshot.strategy_id)

    # 1. Expiry: an expired contract must never remain open.
    if snapshot.expiry_at is not None and current >= snapshot.expiry_at:
        return EXPIRY
    # 2. Forced risk-off.
    if risk_off:
        return RISK_OFF
    # 3. Liquidation precedes the stop: a stop is not guaranteed to fill first.
    if (snapshot.instrument_class in DIRECT_CLASSES
            and snapshot.liquidation_price is not None
            and snapshot.liquidation_price > 0):
        if (snapshot.side == "BUY"
                and snapshot.exit_price <= snapshot.liquidation_price):
            return LIQUIDATION
        if (snapshot.side == "SELL"
                and snapshot.exit_price >= snapshot.liquidation_price):
            return LIQUIDATION
    # 4. Price-based stop and target.
    if snapshot.instrument_class in DIRECT_CLASSES:
        if snapshot.stop_price is not None:
            if snapshot.side == "BUY" and snapshot.exit_price <= snapshot.stop_price:
                return STOP
            if snapshot.side == "SELL" and snapshot.exit_price >= snapshot.stop_price:
                return STOP
        if snapshot.target_price is not None:
            if snapshot.side == "BUY" and snapshot.exit_price >= snapshot.target_price:
                return TARGET
            if snapshot.side == "SELL" and snapshot.exit_price <= snapshot.target_price:
                return TARGET
    else:
        if snapshot.gain_micro_usdt <= -snapshot.stop_amount_micro_usdt:
            return STOP
        if snapshot.gain_micro_usdt >= snapshot.target_amount_micro_usdt:
            return TARGET
    # 5. Trailing stop.
    if (snapshot.trail_enabled and snapshot.trail_distance > 0
            and snapshot.single_leg):
        high = int(snapshot.metadata.get("trailing_high_micro_usdt")
                   or snapshot.entry_mark)
        low = int(snapshot.metadata.get("trailing_low_micro_usdt")
                  or snapshot.entry_mark)
        unit = snapshot.quantity * snapshot.multiplier_e8
        if snapshot.side == "BUY":
            peak_gain = _round_signed((high - snapshot.entry_mark) * unit)
        else:
            peak_gain = _round_signed((snapshot.entry_mark - low) * unit)
        if peak_gain >= snapshot.trail_arm:
            if peak_gain - snapshot.gain_micro_usdt >= snapshot.trail_distance:
                return TRAIL
    # 6. Time stop and expiry proximity.
    if snapshot.expiry_at is not None:
        check = horology.evaluate_position_horology(
            snapshot.strategy_id, snapshot.opened_at, snapshot.expiry_at, current)
        if check.should_close:
            return (EXPIRY_PROXIMITY if check.exit_reason ==
                    "EXPIRY_PROXIMITY_EXIT" else TIME_STOP)
    else:
        cap = snapshot.opened_at + dt.timedelta(minutes=spec.max_hold_minutes)
        if current >= cap:
            return TIME_STOP
    return None


def _update_trailing(conn: sqlite3.Connection, snapshot: PositionSnapshot
                     ) -> None:
    if not snapshot.trail_enabled or not snapshot.single_leg:
        return
    metadata = dict(snapshot.metadata)
    if snapshot.side == "BUY":
        high = max(int(metadata.get("trailing_high_micro_usdt")
                       or snapshot.entry_mark), snapshot.exit_price)
        metadata["trailing_high_micro_usdt"] = high
    else:
        low = min(int(metadata.get("trailing_low_micro_usdt")
                      or snapshot.entry_mark), snapshot.exit_price)
        metadata["trailing_low_micro_usdt"] = low
    conn.execute(
        "UPDATE positions SET metadata_json = ? WHERE trade_id = ?"
        " AND status <> 'CLOSED'",
        (json.dumps(metadata, sort_keys=True), snapshot.trade_id))


def manage_open_positions(
        conn: sqlite3.Connection,
        tickers: Mapping[str, Any],
        books: Mapping[str, matcher.OrderBook],
        matcher_config: Optional[matcher.MatcherConfig] = None,
        direct_config: Optional[direct.DirectConfig] = None,
        now: Optional[dt.datetime] = None,
        underlying_marks: Optional[Mapping[str, int]] = None,
        risk_off: bool = False) -> List[ManagedExit]:
    """Evaluate and close every parent whose own rules require it."""
    current = _utc(now or dt.datetime.now(UTC))
    m_cfg = matcher_config or matcher.MatcherConfig()
    d_cfg = direct_config or direct.DirectConfig()
    closed: List[ManagedExit] = []
    for trade_id, rows in _load(conn).items():
        try:
            snapshot = _snapshot(
                conn, trade_id, rows, tickers, books, underlying_marks,
                now=current)
            if snapshot is None:
                continue
            reason = decide(snapshot, current, risk_off=risk_off)
            if reason is None:
                _update_trailing(conn, snapshot)
                continue
            if snapshot.instrument_class == "OPTION":
                prices = {}
                for row in rows:
                    leg_meta = json.loads(row[8] or "{}")
                    leg_side = str(leg_meta.get("side"))
                    ticker = tickers.get(row[3])
                    book = books.get(row[3])
                    if snapshot.expiry_at is not None and current >= snapshot.expiry_at:
                        mark = (underlying_marks or {}).get(str(row[4]))
                        if mark is None:
                            mark = int(leg_meta.get("underlying_mark_micro_usdt") or 0)
                        price = (max(1, _intrinsic(int(row[13] or 0),
                                                   str(row[5]), mark))
                                 if mark > 0 else
                                 max(1, int(ticker.mark_price_micro_usdt)
                                     if ticker is not None else
                                     int(row[7])))
                    else:
                        price = _quote(book, ticker, leg_side)
                    if price is None:
                        raise ValueError("missing exit quote")
                    prices[row[1]] = price
                result = matcher.settle_parent(
                    conn, trade_id, prices, m_cfg,
                    underlying_marks_micro_usdt=underlying_marks,
                    exit_reason=reason)
            else:
                result = direct.settle_direct(
                    conn, trade_id, snapshot.exit_price, d_cfg,
                    exit_reason=reason, now=current)
            closed.append(ManagedExit(
                trade_id=trade_id, strategy_id=snapshot.strategy_id,
                regime_id=snapshot.regime_id, reason=reason,
                exit_price_micro_usdt=snapshot.exit_price,
                net_pnl_micro_usdt=result.net_realized_pnl_micro_usdt,
                outcome=result.outcome,
                r_multiple=result.r_multiple,
                score_delta=result.score_delta))
        except Exception as exc:
            # Fail closed for this parent; the next sweep retries. A position is
            # never silently marked closed.
            logbook.log_exception(
                "positions", "automatic exit failed; retrying next sweep", exc,
                {"trade_id": trade_id})
            continue
    return closed


__all__ = [
    "UTC", "EXPIRY_BUFFER", "STOP", "TARGET", "TRAIL", "TIME_STOP",
    "EXPIRY", "EXPIRY_PROXIMITY", "RISK_OFF", "LIQUIDATION", "MANUAL",
    "ManagedExit",
    "PositionSnapshot", "decide", "manage_open_positions",
]
