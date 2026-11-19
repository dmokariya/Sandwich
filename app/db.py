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
SEED = ROOT / "db" / "seeds" / "001_reference_data.sql"

WRITE_PRAGMAS = (
    "PRAGMA journal_mode = WAL",
    "PRAGMA synchronous = FULL",
    "PRAGMA foreign_keys = ON",
    "PRAGMA busy_timeout = 30000",
    "PRAGMA temp_store = MEMORY",
)

REQUIRED_TABLES = {
    "system_state",
    "instruments",
    "positions",
    "ledger_entries",
    "funding_rates",
    "constitutional_audit_log",
    "system_logs",
    "backups",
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
        conn.executescript(SEED.read_text(encoding="utf-8"))
        verify_schema(conn)
    except Exception:
        conn.close()
        raise
    return conn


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
        if "rate" in lowered or lowered.endswith("_at"):
            continue  # funding_rate_e8 is a rate; *_at is a timestamp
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
