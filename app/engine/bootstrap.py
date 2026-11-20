"""Deterministic paper-account, oracle and statutory-FX bootstrap.

The live pipeline cannot invent money or prices. This module builds the two
inputs the Sentinel requires from persisted state and the public feed:

* a :class:`PortfolioState` backed by ``account_balances``, open positions,
  ``trade_risk`` and the day's equity snapshot;
* an :class:`OracleState` backed by the underlying ``v2/ticker`` mark and index.

Any missing, null or non-positive input fails closed by returning ``None``.  No
third-party FX HTTP call is ever made; the INR reference rate comes from
``system_config`` with a frozen fallback.
"""
from __future__ import annotations

import datetime as dt
import sqlite3
from decimal import Decimal
from typing import Dict, Mapping, Optional

from app.adapters.delta_client import Ticker
from app.domain import universe, wallet
from app.domain.sentinel import (
    OracleState, PortfolioState, SentinelError, normalize_delta)

UTC = dt.timezone.utc
PAPER_ACCOUNT_ID = "PAPER_TRADING_MAIN"
SETTLEMENT_CURRENCY = "USDT"
PAPER_ALLOCATION_MICRO_USDT = 10_000_000_000
DEFAULT_USDT_INR_PAISE = 8_850
MULTIPLIER_SCALE = 100_000_000


class BootstrapError(RuntimeError):
    """Raised when a persisted value cannot satisfy the bootstrap contract."""


def _utc(value: dt.datetime) -> dt.datetime:
    if not isinstance(value, dt.datetime):
        raise BootstrapError("now must be a datetime")
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _stamp(value: dt.datetime) -> str:
    return _utc(value).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _day(value: dt.datetime) -> str:
    return _utc(value).strftime("%Y-%m-%d")


def _parse_time(text: object) -> Optional[dt.datetime]:
    if not isinstance(text, str) or not text.strip():
        return None
    try:
        parsed = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _round_signed(numerator: int, denominator: int) -> int:
    if denominator <= 0:
        raise BootstrapError("denominator must be positive")
    if numerator >= 0:
        return (numerator + denominator // 2) // denominator
    return -((-numerator + denominator // 2) // denominator)


def ensure_account(conn: sqlite3.Connection,
                   now: Optional[dt.datetime] = None) -> int:
    """Return the USDT paper balance, seeding 10,000 USDT once if absent."""
    row = conn.execute(
        "SELECT balance_micro_usdt FROM account_balances"
        " WHERE account_id = ? AND currency = ?",
        (PAPER_ACCOUNT_ID, SETTLEMENT_CURRENCY)).fetchone()
    if row is not None and row[0] is not None:
        return int(row[0])

    stamp = _stamp(now or dt.datetime.now(UTC))
    try:
        if conn.in_transaction:
            _seed_account(conn, stamp)
        else:
            conn.execute("BEGIN IMMEDIATE")
            try:
                _seed_account(conn, stamp)
                conn.execute("COMMIT")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise
    except sqlite3.Error as exc:
        raise BootstrapError("could not seed paper account: {0}".format(exc)) from exc

    row = conn.execute(
        "SELECT balance_micro_usdt FROM account_balances"
        " WHERE account_id = ? AND currency = ?",
        (PAPER_ACCOUNT_ID, SETTLEMENT_CURRENCY)).fetchone()
    if row is None or row[0] is None:
        raise BootstrapError("paper account balance is missing")
    return int(row[0])


def _seed_account(conn: sqlite3.Connection, stamp: str) -> None:
    conn.execute(
        "INSERT OR IGNORE INTO account_balances"
        " (account_id, currency, balance_micro_usdt, peak_equity_micro_usdt,"
        " updated_at) VALUES (?,?,?,?,?)",
        (PAPER_ACCOUNT_ID, SETTLEMENT_CURRENCY,
         PAPER_ALLOCATION_MICRO_USDT, 0, stamp))


def usdt_inr_reference_rate_paise(conn: sqlite3.Connection) -> int:
    """Read the statutory INR reference; fall back to the frozen 88.50 rate."""
    try:
        row = conn.execute(
            "SELECT config_value FROM system_config WHERE config_key = ?",
            ("USDT_INR_REFERENCE_RATE_PAISE",)).fetchone()
    except sqlite3.Error as exc:
        raise BootstrapError("system_config is unavailable") from exc
    if row is None:
        return DEFAULT_USDT_INR_PAISE
    try:
        value = int(str(row[0]).strip())
    except (TypeError, ValueError):
        return DEFAULT_USDT_INR_PAISE
    return value if value > 0 else DEFAULT_USDT_INR_PAISE


def _open_rows(conn: sqlite3.Connection):
    return conn.execute(
        "SELECT id, trade_id, instrument_symbol, underlying, instrument_type,"
        " quantity, entry_price_micro_usdt, fees_micro_usdt,"
        " funding_micro_usdt, metadata_json, settlement_currency,"
        " entry_price_paise FROM positions"
        " WHERE status = 'OPEN' ORDER BY id").fetchall()


def _mark(ticker: Optional[Ticker]) -> Optional[int]:
    if ticker is None:
        return None
    value = ticker.mark_price_micro_usdt
    return int(value) if isinstance(value, int) and value > 0 else None


def _pnl(side: str, entry: int, mark: int, quantity: int,
         multiplier_e8: int) -> int:
    delta = mark - entry if side == "BUY" else entry - mark
    return _round_signed(delta * quantity * multiplier_e8, MULTIPLIER_SCALE)


def build_portfolio(conn: sqlite3.Connection,
                    tickers: Mapping[str, Ticker],
                    now: Optional[dt.datetime] = None) -> Optional[PortfolioState]:
    """Build the Sentinel portfolio, or ``None`` when any input is unavailable."""
    current_time = _utc(now or dt.datetime.now(UTC))
    try:
        ensure_account(conn, current_time)
        wallet_rows = conn.execute(
            "SELECT COUNT(*) FROM wallet_balances").fetchone()
        if wallet_rows is not None and int(wallet_rows[0]) > 0:
            cash = wallet.cash_usdt_micro(
                conn, usdt_inr_reference_rate_paise(conn))
        else:
            cash = ensure_account(conn, current_time)
        rows = _open_rows(conn)
    except (sqlite3.Error, BootstrapError, ValueError, TypeError):
        return None

    unrealized = 0
    open_fees = 0
    open_funding = 0
    spot_cost_basis = 0
    by_strategy: Dict[str, set] = {}
    trade_ids = set()
    net_delta: Dict[str, Decimal] = {}
    net_vega = 0
    tail_risk: Dict[str, int] = {}
    by_underlying: Dict[str, set] = {}
    gross_exposure: Dict[str, int] = {}
    long_exposure = 0
    short_exposure = 0
    try:
        for row in rows:
            metadata = _json_metadata(row[9])
            side = metadata.get("side")
            multiplier = metadata.get("contract_multiplier_e8")
            instrument_type = str(row[4] or "")
            if side not in ("BUY", "SELL"):
                return None
            if not isinstance(multiplier, int) or multiplier <= 0:
                return None
            ticker = tickers.get(row[2])
            mark = _mark(ticker)
            if mark is None:
                return None
            quantity = int(row[5])
            if quantity <= 0:
                return None
            entry = int(row[6] or 0)
            settlement = str(row[10] or "USDT")
            native_inr = (instrument_type == "SPOT" and settlement == "INR")
            if native_inr:
                entry = int(row[11] or 0)
            sign = Decimal(1) if side == "BUY" else Decimal(-1)
            underlying = str(row[3])
            unit = Decimal(quantity) * Decimal(multiplier) / Decimal(MULTIPLIER_SCALE)
            if instrument_type in ("CALL", "PUT"):
                if ticker is None or ticker.delta is None or ticker.vega_micro_usdt is None:
                    return None
                unrealized += _pnl(side, entry, mark, quantity, multiplier)
                net_vega += int(
                    sign * ticker.vega_micro_usdt * quantity
                    * multiplier / MULTIPLIER_SCALE)
                delta = sign * normalize_delta(ticker.delta, quantity, multiplier)
                if underlying and mark > 0:
                    notional = int(abs(delta) * Decimal(mark))
                else:
                    notional = 0
            elif instrument_type in ("PERP", "FUTURE"):
                unrealized += _pnl(side, entry, mark, quantity, multiplier)
                delta = sign * unit
                notional = int(Decimal(mark) * unit)
            elif instrument_type == "SPOT":
                if side != "BUY" or entry <= 0:
                    return None
                if native_inr:
                    rate = usdt_inr_reference_rate_paise(conn)
                    mark_paise = max(1, int(mark) // 10_000)
                    pnl_paise = _pnl("BUY", entry, mark_paise, quantity,
                                     multiplier)
                    unrealized += _round_signed(
                        pnl_paise * 1_000_000, rate)
                    basis_paise = _round_signed(
                        entry * quantity * multiplier, MULTIPLIER_SCALE)
                    spot_cost_basis += _round_signed(
                        basis_paise * 1_000_000, rate)
                    notional_paise = _round_signed(
                        mark_paise * quantity * multiplier, MULTIPLIER_SCALE)
                    notional = _round_signed(
                        notional_paise * 1_000_000, rate)
                else:
                    unrealized += _pnl(side, entry, mark, quantity, multiplier)
                    spot_cost_basis += int(Decimal(entry) * unit)
                    notional = int(Decimal(mark) * unit)
                delta = unit
            else:
                return None
            open_fees += int(row[7] or 0)
            open_funding += int(row[8] or 0)
            trade_id = str(row[1] or row[0])
            trade_ids.add(trade_id)
            strategy_id = str(metadata.get("strategy_id") or "UNKNOWN")
            by_strategy.setdefault(strategy_id, set()).add(trade_id)
            by_underlying.setdefault(underlying, set()).add(trade_id)
            net_delta[underlying] = net_delta.get(underlying, Decimal(0)) + delta
            gross_exposure[underlying] = gross_exposure.get(underlying, 0) + notional
            if sign > 0:
                long_exposure += notional
            else:
                short_exposure += notional

        risk = _trade_risk(conn, trade_ids)
        if risk is None:
            return None
        margin_committed = sum(item[0] for item in risk.values())
        for trade_id, (_margin, r_contract) in risk.items():
            underlying = _trade_underlying(conn, trade_id)
            if underlying is None:
                return None
            tail_risk[underlying] = tail_risk.get(underlying, 0) + r_contract

        realized = _realized_today(conn, current_time)
        # Cash already excludes the cost basis of spot inventory. Add that
        # inventory back at market so equity is cash + open value, not a
        # price-difference approximation.
        current_equity = (cash + unrealized + spot_cost_basis
                          - open_funding)
        if current_equity < 0:
            return None
        start_equity, peak = _equity_registers(
            conn, current_time, cash, unrealized, current_equity)
        if start_equity is None or peak is None:
            return None

        portfolio = PortfolioState(
            equity_start_of_day_atomic=start_equity,
            current_equity_atomic=current_equity,
            peak_equity_atomic=peak,
            realized_pnl_atomic=realized,
            unrealized_pnl_atomic=unrealized - open_funding,
            margin_committed_atomic=margin_committed,
            wallet_balance_atomic=cash,
            open_positions_count=len(trade_ids),
            open_positions_by_strategy={
                key: len(value) for key, value in by_strategy.items()},
            net_delta_by_underlying=net_delta,
            tail_risk_by_underlying=tail_risk,
            net_vega_micro_usdt=net_vega,
            open_positions_by_underlying={
                key: len(value) for key, value in by_underlying.items()},
            gross_exposure_by_underlying=gross_exposure,
            long_exposure_atomic=long_exposure,
            short_exposure_atomic=short_exposure,
            available_cash_atomic=max(0, cash - margin_committed),
        )
        portfolio.validate()
        return portfolio
    except (sqlite3.Error, BootstrapError, SentinelError, ValueError, TypeError):
        return None


def _json_metadata(raw: object) -> Dict[str, object]:
    import json
    try:
        value = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _trade_risk(conn: sqlite3.Connection,
                trade_ids: set) -> Optional[Dict[str, tuple]]:
    if not trade_ids:
        return {}
    placeholders = ",".join("?" for _ in trade_ids)
    rows = conn.execute(
        "SELECT trade_id, margin_requirement_micro_usdt, r_contract_micro_usdt"
        " FROM trade_risk WHERE trade_id IN ({0})".format(placeholders),
        tuple(sorted(trade_ids))).fetchall()
    result = {str(row[0]): (int(row[1]), int(row[2])) for row in rows}
    if set(result) != trade_ids:
        return None
    return result


def _trade_underlying(conn: sqlite3.Connection, trade_id: str) -> Optional[str]:
    row = conn.execute(
        "SELECT underlying FROM positions WHERE trade_id = ?"
        " ORDER BY id LIMIT 1", (trade_id,)).fetchone()
    if row is None or universe.normalize_underlying(row[0]) is None:
        return None
    return str(row[0])


def _realized_today(conn: sqlite3.Connection, now: dt.datetime) -> int:
    start = _utc(now).replace(hour=0, minute=0, second=0, microsecond=0)
    row = conn.execute(
        "SELECT COALESCE(SUM(pnl_micro_usdt), 0) FROM positions"
        " WHERE status = 'CLOSED' AND closed_at >= ?",
        (_stamp(start),)).fetchone()
    return int(row[0] or 0)


def _equity_registers(conn: sqlite3.Connection, now: dt.datetime,
                      cash: int, unrealized: int, current: int):
    day = _day(now)
    row = conn.execute(
        "SELECT equity_micro_usdt FROM account_equity_snapshots"
        " WHERE account_id = ? AND snapshot_date = ?",
        (PAPER_ACCOUNT_ID, day)).fetchone()
    if row is None:
        conn.execute(
            "INSERT OR IGNORE INTO account_equity_snapshots"
            " (account_id, snapshot_date, cash_micro_usdt,"
            " unrealized_pnl_micro_usdt, equity_micro_usdt, created_at)"
            " VALUES (?,?,?,?,?,?)",
            (PAPER_ACCOUNT_ID, day, cash, unrealized, current, _stamp(now)))
        row = conn.execute(
            "SELECT equity_micro_usdt FROM account_equity_snapshots"
            " WHERE account_id = ? AND snapshot_date = ?",
            (PAPER_ACCOUNT_ID, day)).fetchone()
        if row is None:
            return None, None
    start = int(row[0])

    row = conn.execute(
        "SELECT peak_equity_micro_usdt FROM account_balances"
        " WHERE account_id = ? AND currency = ?",
        (PAPER_ACCOUNT_ID, SETTLEMENT_CURRENCY)).fetchone()
    stored_peak = int(row[0]) if row is not None and row[0] is not None else 0
    peak = max(stored_peak, start, current)
    if peak != stored_peak:
        conn.execute(
            "UPDATE account_balances SET peak_equity_micro_usdt = ?,"
            " updated_at = ? WHERE account_id = ? AND currency = ?",
            (peak, _stamp(now), PAPER_ACCOUNT_ID, SETTLEMENT_CURRENCY))
    return start, peak


def build_oracle(tickers: Mapping[str, Ticker], underlying: str,
                 now: Optional[dt.datetime] = None) -> Optional[OracleState]:
    """Underlying mark/index pair. Age is passed through so Sentinel can veto."""
    if universe.normalize_underlying(underlying) is None:
        return None
    ticker = tickers.get(universe.perpetual_symbol(underlying) or "")
    if ticker is None:
        return None
    mark = int(ticker.mark_price_micro_usdt)
    index = int(ticker.index_price_micro_usdt)
    if mark <= 0 or index <= 0:
        return None
    current = _utc(now or dt.datetime.now(UTC))
    stamped = _parse_time(ticker.timestamp)
    if stamped is None:
        return None
    age = (current - stamped).total_seconds()
    return OracleState(
        mark_price_micro_usdt=mark,
        index_price_micro_usdt=index,
        age_seconds=Decimal(str(max(0.0, round(age, 3)))))


__all__ = [
    "UTC", "PAPER_ACCOUNT_ID", "SETTLEMENT_CURRENCY",
    "PAPER_ALLOCATION_MICRO_USDT", "DEFAULT_USDT_INR_PAISE",
    "BootstrapError", "ensure_account", "usdt_inr_reference_rate_paise",
    "build_portfolio", "build_oracle",
]
