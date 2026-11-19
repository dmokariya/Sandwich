"""SQLite harness: WAL, FULL synchronous persistence, migration and checks.

The harness is domain-agnostic. It knows only that:

* money and base assets are stored in integer atomic units
  (``*_paise``, ``*_micro_usdt``, ``*_satoshi``);
* timestamps are ISO-8601 UTC strings;
* the schema comes from one generated migration file.

There is no floating-point money column and no background writer.
"""
from __future__ import annotations

import pathlib
import sqlite3
from typing import Dict, Set

ROOT = pathlib.Path(__file__).resolve().parents[1]
MIGRATION = ROOT / "db" / "migrations" / "001_schema.sql"
MIGRATION_002 = ROOT / "db" / "migrations" / "002_crypto_ledger.sql"
MIGRATION_003 = ROOT / "db" / "migrations" / "003_underlying_check.sql"
MIGRATION_004 = ROOT / "db" / "migrations" / "004_engine_expansion.sql"
MIGRATION_005 = ROOT / "db" / "migrations" / "005_multi_asset_check.sql"
MIGRATION_006 = ROOT / "db" / "migrations" / "006_quote_currency.sql"
SEED = ROOT / "db" / "seeds" / "001_reference_data.sql"

# Amendment 1.3.0: tables that must accept the Annex A underlying register.
REGISTER_TABLES = ("instruments", "positions", "market_candles", "orders")

WRITE_PRAGMAS = (
    "PRAGMA journal_mode = WAL",
    "PRAGMA synchronous = FULL",
    "PRAGMA foreign_keys = ON",
    "PRAGMA busy_timeout = 30000",
    "PRAGMA temp_store = MEMORY",
)

BASE_TABLES = {
    "system_state",
    "instruments",
    "positions",
    "ledger_entries",
    "funding_rates",
    "constitutional_audit_log",
    "system_logs",
    "backups",
}

PHASE2_TABLES = {
    "strategy_regime_matrix",
    "score_events",
    "market_candles",
    "orders",
    "risk_events",
    "market_regime_history",
    "fx_conversions",
    "tax_reserve_entries",
    "account_balances",
    "account_equity_snapshots",
    "system_config",
    "trade_risk",
}

EXPANSION_TABLES = {
    "signal_events",
    "market_assessments",
    "pipeline_funnel",
    "exit_events",
    "funding_payments",
    "bucket_events",
    "instrument_capabilities",
    "universe_assets",
    "instrument_rejections",
    "discovery_runs",
    "wallet_balances",
    "wallet_ledger",
    "strategy_instrument_stats",
    "combination_outcomes",
    "opportunity_events",
    "exchange_health",
}

REQUIRED_TABLES = BASE_TABLES | PHASE2_TABLES | EXPANSION_TABLES

REQUIRED_TRIGGERS = {
    "trg_power_off_guard",
    "trg_candle_horizon",
    "trg_candle_cap",
    "trg_score_events_no_update",
    "trg_score_events_no_delete",
    "trg_risk_events_no_update",
    "trg_risk_events_no_delete",
    "trg_fx_conversions_no_update",
    "trg_fx_conversions_no_delete",
    "trg_tax_reserve_no_update",
    "trg_tax_reserve_no_delete",
    "trg_signal_events_no_update",
    "trg_signal_events_no_delete",
    "trg_assessments_no_update",
    "trg_assessments_no_delete",
    "trg_exit_events_no_update",
    "trg_exit_events_no_delete",
    "trg_funding_payments_no_update",
    "trg_funding_payments_no_delete",
    "trg_bucket_events_no_update",
    "trg_bucket_events_no_delete",
    "trg_instrument_rejections_no_update",
    "trg_instrument_rejections_no_delete",
    "trg_discovery_runs_no_update",
    "trg_discovery_runs_no_delete",
    "trg_wallet_ledger_no_update",
    "trg_wallet_ledger_no_delete",
    "trg_combination_no_update",
    "trg_combination_no_delete",
    "trg_opportunity_no_update",
    "trg_opportunity_no_delete",
}

ATOMIC_SUFFIXES = ("_paise", "_micro_usdt", "_satoshi")
CURRENCY_WORDS = (
    "price", "amount", "balance", "cost", "pnl", "fee", "premium",
    "funding", "margin", "collateral", "notional",
)


class BootError(RuntimeError):
    """Raised when the database cannot satisfy the boot contract."""


def connect(db_path: pathlib.Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(
        str(db_path), isolation_level=None, timeout=30.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    for pragma in WRITE_PRAGMAS:
        conn.execute(pragma)
    return conn


def initialise(db_path: pathlib.Path) -> sqlite3.Connection:
    conn = connect(db_path)
    try:
        conn.executescript(MIGRATION.read_text(encoding="utf-8"))
        conn.executescript(MIGRATION_002.read_text(encoding="utf-8"))
        if universe_widening_needed(conn):
            try:
                conn.executescript(MIGRATION_003.read_text(encoding="utf-8"))
            except Exception:
                if conn.in_transaction:
                    conn.rollback()
                raise
        conn.executescript(MIGRATION_004.read_text(encoding="utf-8"))
        if multi_asset_check_needed(conn):
            try:
                conn.executescript(MIGRATION_005.read_text(encoding="utf-8"))
            except Exception:
                if conn.in_transaction:
                    conn.rollback()
                raise
        if quote_currency_widening_needed(conn):
            try:
                conn.executescript(MIGRATION_006.read_text(encoding="utf-8"))
            except Exception:
                if conn.in_transaction:
                    conn.rollback()
                raise
        conn.executescript(SEED.read_text(encoding="utf-8"))
        from app.domain import universe as _universe
        for _asset in sorted(_universe.SEED_ASSETS):
            conn.execute(
                "INSERT OR IGNORE INTO universe_assets"
                " (asset_symbol, asset_name, asset_class, authorised,"
                " paper_eligible, live_eligible, source)"
                " VALUES (?,?,?,1,1,0,'seed')",
                (_asset, _asset,
                 "FIAT" if _asset in ("INR", "USD") else
                 ("STABLECOIN" if _asset in ("USDT", "USDC") else "CRYPTO")))
        verify_schema(conn)
    except Exception:
        conn.close()
        raise
    return conn


def universe_widening_needed(conn: sqlite3.Connection) -> bool:
    """True when any stored CHECK still predates amendment 2.0.0.

    All four register tables are inspected, and the instruments table must also
    advertise the SPOT class and the quote-currency column. A partial
    application (for example a lock failure between two table rebuilds) is
    therefore detected and repaired on the next boot instead of being mistaken
    for a completed migration.
    """
    required = {
        "instruments": ("dynamic_universe_v3", "exchange",
                        "'FUTURE'", "quote_currency"),
        "positions": ("exchange", "'FUTURE'", "base_quantity_units"),
        "market_candles": ("exchange",),
        "orders": ("exchange",),
    }
    for table, tokens in required.items():
        row = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?",
            (table,)).fetchone()
        if row is None or not row[0]:
            return False
        if any(token not in row[0] for token in tokens):
            return True
    return False


def quote_currency_widening_needed(conn: sqlite3.Connection) -> bool:
    for table in ("instruments", "instrument_capabilities"):
        row = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name=?",
            (table,)).fetchone()
        if row is None or not row[0]:
            continue
        if "USDC" not in row[0] or "FDUSD" not in row[0]:
            return True
    return False


def multi_asset_check_needed(conn: sqlite3.Connection) -> bool:
    """True when an event table still carries the four-asset CHECK."""
    for table in ("signal_events", "market_assessments",
                  "instrument_capabilities"):
        row = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?",
            (table,)).fetchone()
        if row is None or not row[0]:
            continue
        if "underlying IN ('BTC', 'ETH', 'SOL', 'XRP')" in row[0]:
            return True
        if "exchange" not in row[0]:
            return True
        if table == "signal_events" and "FUTURE" not in row[0]:
            return True
    return False


def verify_schema(conn: sqlite3.Connection) -> None:
    """Fail closed if the database cannot honour the persistence contract."""
    names: Set[str] = {
        row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'")}
    missing = REQUIRED_TABLES - names
    if missing:
        raise BootError("missing tables: {0}".format(", ".join(sorted(missing))))

    row = conn.execute(
        "SELECT COUNT(*) FROM system_state WHERE id = 1").fetchone()
    if row is None or row[0] != 1:
        raise BootError("system_state must contain exactly one row")

    buckets = conn.execute(
        "SELECT COUNT(*) FROM strategy_regime_matrix").fetchone()[0]
    strategies = conn.execute(
        "SELECT COUNT(DISTINCT strategy_id) FROM strategy_regime_matrix"
    ).fetchone()[0]
    regimes = conn.execute(
        "SELECT COUNT(DISTINCT regime_id) FROM strategy_regime_matrix"
    ).fetchone()[0]
    if (buckets, strategies, regimes) != (120, 20, 6):
        raise BootError(
            "expected 120 buckets (20x6), found {0} ({1}x{2})".format(
                buckets, strategies, regimes))

    triggers = {row[0] for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'trigger'")}
    missing_triggers = REQUIRED_TRIGGERS - triggers
    if missing_triggers:
        raise BootError("missing triggers: {0}".format(
            ", ".join(sorted(missing_triggers))))

    for table in REGISTER_TABLES:
        row = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?",
            (table,)).fetchone()
        if row is None or not row[0]:
            raise BootError("{0} is missing".format(table))
        if "exchange" not in row[0]:
            raise BootError(
                "{0} does not carry the multi-venue exchange column".format(
                    table))
        if table == "instruments" and "dynamic_universe_v3" not in row[0]:
            raise BootError(
                "instruments does not carry the dynamic universe shape")
        if table in ("instruments", "positions") and "'FUTURE'" not in row[0]:
            raise BootError(
                "{0} does not accept the FUTURE instrument class".format(table))
        if table == "instruments" and "quote_currency" not in row[0]:
            raise BootError(
                "instruments does not carry the venue quote currency")

    financial = _financial_columns(conn)
    for table, column, declared in financial:
        if not column.endswith(ATOMIC_SUFFIXES):
            raise BootError(
                "{0}.{1} stores money but is not named *_paise, *_micro_usdt "
                "or *_satoshi".format(table, column))
        if "INT" not in declared.upper():
            raise BootError(
                "{0}.{1} must be INTEGER, found {2}".format(table, column, declared))

    real_columns = [
        (table, column)
        for table, column, declared in _all_columns(conn)
        if declared.upper() == "REAL"
    ]
    if real_columns:
        raise BootError(
            "floating-point columns are prohibited: {0}".format(
                ", ".join("{0}.{1}".format(t, c) for t, c in real_columns)))


def _all_columns(conn: sqlite3.Connection):
    for (table,) in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
            " AND name NOT LIKE 'sqlite_%'"):
        for row in conn.execute("PRAGMA table_info({0})".format(table)):
            yield table, row[1], row[2]


def _financial_columns(conn: sqlite3.Connection):
    for table, column, declared in _all_columns(conn):
        lowered = column.lower()
        if ("rate" in lowered or "version" in lowered
                or lowered.endswith(("_at", "_ms", "_seconds", "_bytes", "_count"))):
            continue  # rates/versions/timestamps/counters are not money
        if any(word in lowered for word in CURRENCY_WORDS):
            yield table, column, declared


def active_positions(conn: sqlite3.Connection) -> int:
    return conn.execute(
        "SELECT COUNT(*) FROM positions WHERE status <> 'CLOSED'").fetchone()[0]


def counts(conn: sqlite3.Connection) -> Dict[str, int]:
    return {
        "positions_active": active_positions(conn),
        "positions_total": conn.execute(
            "SELECT COUNT(*) FROM positions").fetchone()[0],
        "ledger_entries": conn.execute(
            "SELECT COUNT(*) FROM ledger_entries").fetchone()[0],
        "audit_events": conn.execute(
            "SELECT COUNT(*) FROM constitutional_audit_log").fetchone()[0],
        "buckets": conn.execute(
            "SELECT COUNT(*) FROM strategy_regime_matrix").fetchone()[0],
    }


def pragma_state(conn: sqlite3.Connection) -> Dict[str, str]:
    return {
        "journal_mode": str(conn.execute("PRAGMA journal_mode").fetchone()[0]),
        "synchronous": str(conn.execute("PRAGMA synchronous").fetchone()[0]),
        "foreign_keys": str(conn.execute("PRAGMA foreign_keys").fetchone()[0]),
    }


def checkpoint(conn: sqlite3.Connection) -> None:
    """Flush the WAL so a snapshot/archive sees every committed page."""
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
