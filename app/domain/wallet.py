"""Internal multi-currency paper wallet.

The wallet is an auditable internal ledger, never a claim that funds exist at an
exchange. Every mutation writes an append-only ``wallet_ledger`` row and updates
one ``wallet_balances`` row atomically.

Units are integer atomic:
* INR -> paise (100);
* USDT/USD/USDC -> 1e-6;
* crypto base assets -> 1e-8.
"""
from __future__ import annotations

import datetime as dt
import json
import sqlite3
import uuid
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Dict, Mapping, Optional, Tuple

from app.domain import venues

UTC = dt.timezone.utc
PAPER_ACCOUNT = "PAPER_TRADING_MAIN"
DEFAULT_EXCHANGES = (venues.DELTA, venues.BINANCE_SPOT, venues.BINANCE_FUTURES)
EIGHT = 100_000_000
INITIAL_USDT_MICRO = 10_000_000_000
# 10 lakh INR paper allocation (10,00,000 INR = 100,000,000 paise).
INITIAL_INR_PAISE = 100_000_000
# Initial paper allocation. It is an internal transfer, not an exchange claim.
INITIAL_SPLIT = {
    venues.DELTA: 4_000_000_000,
    venues.BINANCE_SPOT: 3_000_000_000,
    venues.BINANCE_FUTURES: 3_000_000_000,
}


class WalletError(ValueError):
    """Invalid wallet mutation or insufficient internal balance."""


def _now() -> str:
    return dt.datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def wallet_id(exchange: str, currency: str) -> str:
    return "{0}:{1}".format(str(exchange).upper(), str(currency).upper())


def ensure_wallets(conn: sqlite3.Connection,
                   exchanges=DEFAULT_EXCHANGES) -> int:
    """Seed the internal wallet split once from the legacy paper balance."""
    row = conn.execute("SELECT COUNT(*) FROM wallet_balances").fetchone()
    if row is not None and int(row[0]) > 0:
        return int(row[0])
    account = conn.execute(
        "SELECT balance_micro_usdt FROM account_balances"
        " WHERE account_id = ? AND currency = 'USDT'",
        (PAPER_ACCOUNT,)).fetchone()
    total = int(account[0]) if account is not None and account[0] else INITIAL_USDT_MICRO
    shares = {
        venues.DELTA: total * 40 // 100,
        venues.BINANCE_SPOT: total * 30 // 100,
        venues.BINANCE_FUTURES: total - (total * 40 // 100) - (total * 30 // 100),
    }
    conn.execute("BEGIN IMMEDIATE")
    try:
        for exchange in exchanges:
            units = shares.get(exchange, 0) if exchange in shares else INITIAL_SPLIT.get(exchange, 0)
            _ensure_row(conn, exchange, "USDT", units)
            _ensure_row(conn, exchange, "INR", 0)
            if units:
                _ledger(conn, exchange, "USDT", "INITIAL_ALLOCATION",
                        units, units, "paper-allocation:" + exchange, {})
        conn.execute("COMMIT")
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    return len(exchanges) * 2


def ensure_inr_allocation(conn: sqlite3.Connection, exchange: str,
                          paise: int = INITIAL_INR_PAISE) -> int:
    """Seed the 10-lakh INR paper allocation once, append-only."""
    if paise <= 0:
        return 0
    existing = conn.execute(
        "SELECT COUNT(*) FROM wallet_ledger WHERE exchange=?"
        " AND currency='INR' AND entry_type='INITIAL_INR_ALLOCATION'",
        (exchange,)).fetchone()[0]
    if existing:
        return balance(conn, exchange, "INR")
    conn.execute("BEGIN IMMEDIATE")
    try:
        _ensure_row(conn, exchange, "INR", 0)
        current = balance(conn, exchange, "INR")
        new = current + paise
        conn.execute(
            "UPDATE wallet_balances SET holding_units=?, available_units=?,"
            " updated_at=? WHERE wallet_id=?",
            (new, new, _now(), wallet_id(exchange, "INR")))
        _ledger(conn, exchange, "INR", "INITIAL_INR_ALLOCATION", paise, new,
                "paper-inr-allocation:" + exchange, {"paper_only": True})
        conn.execute("COMMIT")
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    return new


def _ensure_row(conn: sqlite3.Connection, exchange: str, currency: str,
                units: int) -> None:
    scale = venues.atomic_scale(currency)
    conn.execute(
        "INSERT OR IGNORE INTO wallet_balances"
        " (wallet_id, exchange, currency, atomic_scale, holding_units,"
        " available_units, reserved_units, updated_at)"
        " VALUES (?,?,?,?,?,?,0,?)",
        (wallet_id(exchange, currency), exchange, currency, scale,
         int(units), int(units), _now()))


def _ledger(conn: sqlite3.Connection, exchange: str, currency: str,
            entry_type: str, delta: int, after: int, reference: str,
            metadata: Mapping[str, Any]) -> None:
    conn.execute(
        "INSERT INTO wallet_ledger (wallet_id, entry_type, exchange, currency,"
        " atomic_scale, delta_units, units_after, reference, metadata_json,"
        " created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (wallet_id(exchange, currency), entry_type, exchange, currency,
         venues.atomic_scale(currency), int(delta), int(after), reference,
         json.dumps(dict(metadata), sort_keys=True, default=str), _now()))


def balance(conn: sqlite3.Connection, exchange: str, currency: str) -> int:
    row = conn.execute(
        "SELECT holding_units FROM wallet_balances WHERE wallet_id = ?",
        (wallet_id(exchange, currency),)).fetchone()
    return int(row[0]) if row is not None else 0


def post(conn: sqlite3.Connection, exchange: str, currency: str,
         entry_type: str, delta_units: int, reference: str = "",
         metadata: Optional[Mapping[str, Any]] = None,
         allow_overdraft: bool = False) -> int:
    """Post one atomic wallet delta; returns the new balance."""
    if not entry_type:
        raise WalletError("entry_type is required")
    if not isinstance(delta_units, int) or isinstance(delta_units, bool):
        raise WalletError("delta_units must be an integer")
    outer = conn.in_transaction
    if not outer:
        conn.execute("BEGIN IMMEDIATE")
    try:
        _ensure_row(conn, exchange, currency, 0)
        current = balance(conn, exchange, currency)
        new = current + delta_units
        if new < 0 and not allow_overdraft:
            raise WalletError("insufficient {0} at {1}".format(currency, exchange))
        conn.execute(
            "UPDATE wallet_balances SET holding_units = ?,"
            " available_units = ?, updated_at = ? WHERE wallet_id = ?",
            (new, new, _now(), wallet_id(exchange, currency)))
        _ledger(conn, exchange, currency, entry_type, delta_units, new,
                reference, metadata or {})
        if not outer:
            conn.execute("COMMIT")
    except Exception:
        if not outer and conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    return new


def transfer(conn: sqlite3.Connection, from_exchange: str, to_exchange: str,
             currency: str, units: int, reference: str = "") -> Tuple[int, int]:
    """Internal exchange-to-exchange allocation, fully auditable."""
    if units <= 0:
        raise WalletError("transfer units must be positive")
    outer = conn.in_transaction
    if not outer:
        conn.execute("BEGIN IMMEDIATE")
    try:
        source = balance(conn, from_exchange, currency)
        if source < units:
            raise WalletError("insufficient internal balance for transfer")
        _ensure_row(conn, to_exchange, currency, 0)
        source_after = source - units
        target_after = balance(conn, to_exchange, currency) + units
        conn.execute(
            "UPDATE wallet_balances SET holding_units = ?, available_units = ?,"
            " updated_at = ? WHERE wallet_id = ?",
            (source_after, source_after, _now(),
             wallet_id(from_exchange, currency)))
        conn.execute(
            "UPDATE wallet_balances SET holding_units = ?, available_units = ?,"
            " updated_at = ? WHERE wallet_id = ?",
            (target_after, target_after, _now(),
             wallet_id(to_exchange, currency)))
        _ledger(conn, from_exchange, currency, "INTERNAL_TRANSFER_OUT",
                -units, source_after, reference,
                {"to": to_exchange, "internal": True})
        _ledger(conn, to_exchange, currency, "INTERNAL_TRANSFER_IN",
                units, target_after, reference,
                {"from": from_exchange, "internal": True})
        if not outer:
            conn.execute("COMMIT")
    except Exception:
        if not outer and conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    return source_after, target_after


def _paise(usdt_micro: int, rate_paise: int) -> int:
    if rate_paise <= 0:
        raise WalletError("USDT/INR rate must be positive")
    return int((Decimal(usdt_micro) * Decimal(rate_paise)
                / Decimal(1_000_000)).quantize(
                    Decimal("1"), rounding=ROUND_HALF_UP))


def convert_usdt_to_inr(conn: sqlite3.Connection, exchange: str,
                        usdt_micro: int, rate_paise: int,
                        reference: str = "") -> int:
    """Convert internal USDT to INR at an explicit, recorded rate."""
    if usdt_micro <= 0:
        raise WalletError("conversion amount must be positive")
    paise = _paise(usdt_micro, rate_paise)
    conversion_id = "FX-{0}".format(uuid.uuid4().hex[:16])
    outer = conn.in_transaction
    if not outer:
        conn.execute("BEGIN IMMEDIATE")
    try:
        usdt = balance(conn, exchange, "USDT")
        if usdt < usdt_micro:
            raise WalletError("insufficient USDT for conversion")
        _ensure_row(conn, exchange, "INR", 0)
        inr = balance(conn, exchange, "INR")
        conn.execute(
            "UPDATE wallet_balances SET holding_units = ?, available_units = ?,"
            " updated_at = ? WHERE wallet_id = ?",
            (usdt - usdt_micro, usdt - usdt_micro, _now(),
             wallet_id(exchange, "USDT")))
        conn.execute(
            "UPDATE wallet_balances SET holding_units = ?, available_units = ?,"
            " updated_at = ? WHERE wallet_id = ?",
            (inr + paise, inr + paise, _now(),
             wallet_id(exchange, "INR")))
        _ledger(conn, exchange, "USDT", "FX_CONVERSION_OUT", -usdt_micro,
                usdt - usdt_micro, conversion_id,
                {"to": "INR", "rate_paise": rate_paise})
        _ledger(conn, exchange, "INR", "FX_CONVERSION_IN", paise, inr + paise,
                conversion_id, {"from": "USDT", "rate_paise": rate_paise})
        conn.execute(
            "INSERT INTO fx_conversions (conversion_id, from_currency,"
            " to_currency, rate_e8, amount_from_micro_usdt, amount_to_paise,"
            " reference, converted_at) VALUES (?,?,?,?,?,?,?,?)",
            (conversion_id, "USDT", "INR", rate_paise * 1_000_000,
             usdt_micro, paise, reference or "internal", _now()))
        if not outer:
            conn.execute("COMMIT")
    except Exception:
        if not outer and conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    return paise


def convert_inr_to_usdt(conn: sqlite3.Connection, exchange: str,
                        paise: int, rate_paise: int,
                        reference: str = "") -> int:
    if paise <= 0:
        raise WalletError("conversion amount must be positive")
    if rate_paise <= 0:
        raise WalletError("USDT/INR rate must be positive")
    micro = int((Decimal(paise) * Decimal(1_000_000)
                 / Decimal(rate_paise)).quantize(
                     Decimal("1"), rounding=ROUND_HALF_UP))
    conversion_id = "FX-{0}".format(uuid.uuid4().hex[:16])
    outer = conn.in_transaction
    if not outer:
        conn.execute("BEGIN IMMEDIATE")
    try:
        inr = balance(conn, exchange, "INR")
        if inr < paise:
            raise WalletError("insufficient INR for conversion")
        _ensure_row(conn, exchange, "USDT", 0)
        usdt = balance(conn, exchange, "USDT")
        conn.execute(
            "UPDATE wallet_balances SET holding_units = ?, available_units = ?,"
            " updated_at = ? WHERE wallet_id = ?",
            (inr - paise, inr - paise, _now(), wallet_id(exchange, "INR")))
        conn.execute(
            "UPDATE wallet_balances SET holding_units = ?, available_units = ?,"
            " updated_at = ? WHERE wallet_id = ?",
            (usdt + micro, usdt + micro, _now(), wallet_id(exchange, "USDT")))
        _ledger(conn, exchange, "INR", "FX_CONVERSION_OUT", -paise,
                inr - paise, conversion_id, {"to": "USDT", "rate_paise": rate_paise})
        _ledger(conn, exchange, "USDT", "FX_CONVERSION_IN", micro,
                usdt + micro, conversion_id, {"from": "INR", "rate_paise": rate_paise})
        conn.execute(
            "INSERT INTO fx_conversions (conversion_id, from_currency,"
            " to_currency, rate_e8, amount_from_paise, amount_to_micro_usdt,"
            " reference, converted_at) VALUES (?,?,?,?,?,?,?,?)",
            (conversion_id, "INR", "USDT", rate_paise * 1_000_000, paise, micro,
             reference or "internal", _now()))
        if not outer:
            conn.execute("COMMIT")
    except Exception:
        if not outer and conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    return micro


def cash_usdt_micro(conn: sqlite3.Connection, rate_paise: int) -> int:
    """Stablecoin + INR cash in micro-USDT. Crypto inventory is excluded."""
    rows = conn.execute(
        "SELECT currency, holding_units FROM wallet_balances").fetchall()
    total = 0
    for currency, units in rows:
        code = str(currency).upper()
        if code in ("USDT", "USD", "USDC", "FDUSD"):
            total += int(units)
        elif code == "INR" and rate_paise > 0:
            total += int((Decimal(int(units)) * Decimal(1_000_000)
                          / Decimal(rate_paise)).quantize(Decimal("1")))
    return total


def consolidated_valuation(
        conn: sqlite3.Connection, prices_micro_usdt: Mapping[str, int],
        rate_paise: int) -> Dict[str, Any]:
    """Value every wallet in INR paise using verified marks.

    Crypto holdings are marked in USDT then converted at the statutory rate.
    Missing marks are reported, never guessed.
    """
    if rate_paise <= 0:
        raise WalletError("USDT/INR rate must be positive")
    rows = conn.execute(
        "SELECT exchange, currency, atomic_scale, holding_units"
        " FROM wallet_balances ORDER BY exchange, currency").fetchall()
    total_paise = 0
    missing = []
    items = []
    for exchange, currency, scale, units in rows:
        code = str(currency).upper()
        value_paise = 0
        if code == "INR":
            value_paise = int(units)
        elif code in ("USDT", "USD", "USDC", "FDUSD"):
            value_paise = _paise(int(units), rate_paise)
        else:
            price = prices_micro_usdt.get(code)
            if price is None:
                missing.append(code)
            else:
                usdt_micro = int(
                    Decimal(int(units)) * Decimal(int(price))
                    / Decimal(int(scale)))
                value_paise = _paise(usdt_micro, rate_paise)
        total_paise += value_paise
        items.append({
            "exchange": exchange, "currency": code,
            "units": int(units), "atomic_scale": int(scale),
            "value_paise": value_paise,
        })
    return {"total_paise": total_paise, "items": items, "missing_marks": missing}


__all__ = [
    "UTC", "PAPER_ACCOUNT", "DEFAULT_EXCHANGES", "INITIAL_USDT_MICRO",
    "INITIAL_SPLIT", "WalletError", "wallet_id", "ensure_wallets", "balance",
    "post", "transfer", "convert_usdt_to_inr", "convert_inr_to_usdt",
    "cash_usdt_micro", "consolidated_valuation", "reconciliation",
    "sync_account_mirror",
]


def reconciliation(conn: sqlite3.Connection, rate_paise: int,
                    tickers: Optional[Mapping[str, Any]] = None,
                    underlying_marks: Optional[Mapping[str, int]] = None
                    ) -> Dict[str, Any]:
    """Full paper NAV reconciliation.

    Checks:
    * wallet balances against their append-only ledger;
    * wallet cash (stablecoin + INR) against the legacy account mirror;
    * realised score events against closed-position P&L and duplicate scores;
    * NAV identity: cash + open contribution == initial capital + realised
      P&L - open entry fees + open contribution contribution adjustment.
    """
    wallet_cash = cash_usdt_micro(conn, rate_paise)
    usdt_cash = 0
    inr_cash_paise = 0
    for currency, units in conn.execute(
            "SELECT currency, holding_units FROM wallet_balances"):
        code = str(currency).upper()
        if code in ("USDT", "USD", "USDC", "FDUSD"):
            usdt_cash += int(units)
        elif code == "INR":
            inr_cash_paise += int(units)
    row = conn.execute(
        "SELECT balance_micro_usdt FROM account_balances"
        " WHERE account_id = ? AND currency = 'USDT'",
        (PAPER_ACCOUNT,)).fetchone()
    account_cash = int(row[0]) if row is not None and row[0] is not None else 0
    inr_row = conn.execute(
        "SELECT balance_paise FROM account_balances"
        " WHERE account_id = ? AND currency = 'INR'",
        (PAPER_ACCOUNT,)).fetchone()
    account_inr_paise = (
        int(inr_row[0]) if inr_row is not None and inr_row[0] is not None
        else 0)

    ledger_issues = []
    initial = 0
    ledger_totals: Dict[str, int] = {}
    for exchange, currency, units in conn.execute(
            "SELECT exchange, currency, holding_units FROM wallet_balances"):
        total = int(conn.execute(
            "SELECT COALESCE(SUM(delta_units),0) FROM wallet_ledger"
            " WHERE exchange=? AND currency=?", (exchange, currency)
        ).fetchone()[0])
        ledger_totals[wallet_id(exchange, currency)] = total
        if total != int(units):
            ledger_issues.append({
                "wallet_id": wallet_id(exchange, currency),
                "balance_units": int(units), "ledger_units": total})
        if currency == "USDT":
            initial += int(conn.execute(
                "SELECT COALESCE(SUM(delta_units),0) FROM wallet_ledger"
                " WHERE exchange=? AND currency='USDT'"
                " AND entry_type='INITIAL_ALLOCATION'", (exchange,)
            ).fetchone()[0])
        elif currency == "INR" and rate_paise > 0:
            inr_initial = int(conn.execute(
                "SELECT COALESCE(SUM(delta_units),0) FROM wallet_ledger"
                " WHERE exchange=? AND currency='INR'"
                " AND entry_type='INITIAL_INR_ALLOCATION'", (exchange,)
            ).fetchone()[0])
            initial += int((Decimal(inr_initial) * Decimal(1_000_000)
                            / Decimal(rate_paise)).quantize(Decimal("1")))

    open_unrealized = 0
    open_option_unrealized = 0
    open_spot_mark = 0
    open_entry_fees = 0
    open_funding = 0
    open_count = 0
    marks_missing = []
    for (trade_id, symbol, underlying, instrument_type, strike, settlement,
         quantity, multiplier, entry_micro, entry_paise, fees_micro,
         funding_micro, metadata_json) in conn.execute(
            "SELECT trade_id, instrument_symbol, underlying, instrument_type,"
            " strike_price_micro_usdt, settlement_currency, quantity,"
            " contract_multiplier, entry_price_micro_usdt, entry_price_paise,"
            " fees_micro_usdt, funding_micro_usdt, metadata_json FROM positions"
            " WHERE status <> 'CLOSED' ORDER BY id"):
        open_count += 1
        metadata = json.loads(metadata_json or "{}")
        # Positions.fees_micro_usdt stores the exchange fee only. Cash was
        # debited fee + GST, so include GST in the open-cost adjustment.
        open_entry_fees += (int(fees_micro or 0)
                            + int(metadata.get("entry_gst_micro_usdt") or 0))
        open_funding += int(funding_micro or 0)
        side = metadata.get("side")
        multiplier = int(multiplier or 0)
        quantity = int(quantity or 0)
        unit = Decimal(quantity) * Decimal(multiplier) / Decimal(EIGHT)
        ticker = (tickers or {}).get(symbol)
        if ticker is None and ":" in symbol:
            ticker = (tickers or {}).get(symbol.split(":", 1)[1])
        if ticker is None or multiplier <= 0 or quantity <= 0:
            # Options are marked from the live underlying index exactly as
            # the position manager does: intrinsic value, never a guessed
            # premium.
            mark_value = (underlying_marks or {}).get(str(underlying))
            if (mark_value and mark_value > 0 and multiplier > 0
                    and quantity > 0 and str(instrument_type).upper()
                    in ("CALL", "PUT") and int(strike or 0) > 0):
                if str(instrument_type).upper() == "CALL":
                    mark = max(0, int(mark_value) - int(strike))
                else:
                    mark = max(0, int(strike) - int(mark_value))
            else:
                marks_missing.append(symbol)
                continue
        else:
            mark = int(ticker.mark_price_micro_usdt or 0)
        if instrument_type == "SPOT" and settlement == "INR":
            if rate_paise <= 0:
                marks_missing.append(symbol)
                continue
            mark_paise = max(1, mark // 10_000)
            entry = int(entry_paise or 1)
            contribution_paise = int(
                (Decimal(mark_paise) * unit).quantize(Decimal("1")))
            mark_micro = int(
                (Decimal(contribution_paise) * Decimal(1_000_000)
                 / Decimal(rate_paise)).quantize(Decimal("1")))
            open_spot_mark += mark_micro
            open_unrealized += mark_micro - int(
                (Decimal(entry) * unit * Decimal(1_000_000)
                 / Decimal(rate_paise)).quantize(Decimal("1")))
        elif instrument_type == "SPOT":
            mark_value = int((Decimal(mark) * unit).quantize(Decimal("1")))
            cost_value = int(
                (Decimal(int(entry_micro or 0)) * unit).quantize(Decimal("1")))
            open_spot_mark += mark_value
            open_unrealized += mark_value - cost_value
        else:
            entry = int(entry_micro or 0)
            sign = 1 if side == "BUY" else -1
            contribution = sign * int(
                (Decimal(mark - entry) * unit).quantize(Decimal("1")))
            open_unrealized += contribution
            open_option_unrealized += contribution

    closed_pnl = int(conn.execute(
        "SELECT COALESCE(SUM(net_pnl_micro_usdt),0) FROM score_events"
    ).fetchone()[0])
    closed_positions_pnl = int(conn.execute(
        "SELECT COALESCE(SUM(pnl_micro_usdt),0) FROM positions"
        " WHERE status='CLOSED'").fetchone()[0])
    duplicate_scores = int(conn.execute(
        "SELECT COUNT(*) FROM (SELECT trade_id FROM score_events"
        " GROUP BY trade_id HAVING COUNT(*) > 1)").fetchone()[0])
    tds_reserved = int(conn.execute(
        "SELECT COALESCE(SUM(amount_micro_usdt),0)"
        " FROM tax_reserve_entries").fetchone()[0])
    nav = wallet_cash + open_spot_mark + open_option_unrealized
    expected_nav = (initial + closed_pnl - open_entry_fees
                    + open_unrealized - open_funding)
    return {
        "wallet_cash_micro_usdt": wallet_cash,
        "usdt_cash_micro_usdt": usdt_cash,
        "inr_cash_paise": inr_cash_paise,
        "account_cash_micro_usdt": account_cash,
        "account_difference_micro_usdt": usdt_cash - account_cash,
        "account_inr_paise": account_inr_paise,
        "account_inr_difference_paise": inr_cash_paise - account_inr_paise,
        "initial_capital_micro_usdt": initial,
        "realised_pnl_micro_usdt": closed_pnl,
        "closed_position_pnl_micro_usdt": closed_positions_pnl,
        "unrealised_contribution_micro_usdt": open_unrealized,
        "open_spot_inventory_micro_usdt": open_spot_mark,
        "open_position_entry_fees_micro_usdt": open_entry_fees,
        "open_funding_micro_usdt": open_funding,
        "tds_reserved_micro_usdt": tds_reserved,
        "open_positions": open_count,
        "nav_micro_usdt": nav,
        "expected_nav_micro_usdt": expected_nav,
        "nav_difference_micro_usdt": nav - expected_nav,
        "ledger_issues": ledger_issues,
        "marks_missing": marks_missing,
        "duplicate_scores": duplicate_scores,
        "score_vs_position_difference_micro_usdt": (
            closed_pnl + tds_reserved - closed_positions_pnl),
        "reconciled": (usdt_cash == account_cash
                       and inr_cash_paise == account_inr_paise
                       and not ledger_issues
                       and not marks_missing
                       and duplicate_scores == 0
                       and abs(nav - expected_nav) <= 10
                       and abs(closed_pnl + tds_reserved
                               - closed_positions_pnl) <= 10),
    }


def sync_account_mirror(conn: sqlite3.Connection, rate_paise: int) -> int:
    """Mirror USDT and INR cash into the legacy account rows separately.

    The USDT row holds stablecoin cash only; the INR row holds paise. The
    combined NAV is reported by :func:`reconciliation`, never by relabelling
    10 lakh INR as USDT. Returns the USDT cash balance in micro-USDT.
    """
    usdt_cash = 0
    inr_paise = 0
    for currency, units in conn.execute(
            "SELECT currency, holding_units FROM wallet_balances"):
        code = str(currency).upper()
        if code in ("USDT", "USD", "USDC", "FDUSD"):
            usdt_cash += int(units)
        elif code == "INR":
            inr_paise += int(units)
    stamp = dt.datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
    conn.execute(
        "INSERT INTO account_balances (account_id, currency,"
        " balance_micro_usdt, peak_equity_micro_usdt, updated_at)"
        " VALUES (?, 'USDT', ?, 0, ?)"
        " ON CONFLICT(account_id, currency) DO UPDATE SET"
        " balance_micro_usdt = excluded.balance_micro_usdt,"
        " updated_at = excluded.updated_at",
        (PAPER_ACCOUNT, usdt_cash, stamp))
    conn.execute(
        "INSERT INTO account_balances (account_id, currency,"
        " balance_paise, peak_equity_micro_usdt, updated_at)"
        " VALUES (?, 'INR', ?, 0, ?)"
        " ON CONFLICT(account_id, currency) DO UPDATE SET"
        " balance_paise = excluded.balance_paise,"
        " updated_at = excluded.updated_at",
        (PAPER_ACCOUNT, inr_paise, stamp))
    return usdt_cash
