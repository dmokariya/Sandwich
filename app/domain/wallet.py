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
INITIAL_USDT_MICRO = 10_000_000_000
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


def reconciliation(conn: sqlite3.Connection, rate_paise: int) -> Dict[str, Any]:
    """Reconcile internal wallet cash with the legacy account mirror.

    Returns differences rather than silently repairing them. The account mirror
    is expected to equal stablecoin + INR cash in USDT-equivalent micro-units.
    """
    wallet_cash = cash_usdt_micro(conn, rate_paise)
    row = conn.execute(
        "SELECT balance_micro_usdt FROM account_balances"
        " WHERE account_id = ? AND currency = 'USDT'",
        (PAPER_ACCOUNT,)).fetchone()
    account_cash = int(row[0]) if row is not None and row[0] is not None else 0
    open_positions = int(conn.execute(
        "SELECT COUNT(DISTINCT trade_id) FROM positions"
        " WHERE status <> 'CLOSED'").fetchone()[0])
    closed_positions = int(conn.execute(
        "SELECT COUNT(*) FROM positions WHERE status='CLOSED'").fetchone()[0])
    score_events = int(conn.execute(
        "SELECT COUNT(*) FROM score_events").fetchone()[0])
    duplicate_scores = int(conn.execute(
        "SELECT COUNT(*) FROM (SELECT trade_id FROM score_events"
        " GROUP BY trade_id HAVING COUNT(*) > 1)").fetchone()[0])
    return {
        "wallet_cash_micro_usdt": wallet_cash,
        "account_cash_micro_usdt": account_cash,
        "difference_micro_usdt": wallet_cash - account_cash,
        "open_positions": open_positions,
        "closed_positions": closed_positions,
        "score_events": score_events,
        "duplicate_scores": duplicate_scores,
        "reconciled": (wallet_cash == account_cash
                       and duplicate_scores == 0),
    }


def sync_account_mirror(conn: sqlite3.Connection, rate_paise: int) -> int:
    """Set the legacy USDT mirror to the wallet's cash valuation."""
    total = cash_usdt_micro(conn, rate_paise)
    conn.execute(
        "UPDATE account_balances SET balance_micro_usdt = ?, updated_at = ?"
        " WHERE account_id = ? AND currency = 'USDT'",
        (total, dt.datetime.now(UTC).strftime(
            "%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z", PAPER_ACCOUNT))
    return total
