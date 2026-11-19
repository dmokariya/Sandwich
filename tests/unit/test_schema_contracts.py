"""Schema contracts: crypto instruments, integer scales, triggers, UTC time."""
from __future__ import annotations

import pathlib
import re
import sqlite3
import unittest

from app import db

ROOT = pathlib.Path(__file__).resolve().parents[2]
SCHEMA = ROOT / "db" / "migrations" / "001_schema.sql"
SEED = ROOT / "db" / "seeds" / "001_reference_data.sql"


def fresh_db() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA.read_text(encoding="utf-8"))
    conn.executescript(SEED.read_text(encoding="utf-8"))
    return conn


def columns(conn: sqlite3.Connection):
    for (table,) in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
            " AND name NOT LIKE 'sqlite_%'"):
        for row in conn.execute("PRAGMA table_info({0})".format(table)):
            yield table, row[1], row[2]


class SchemaPresence(unittest.TestCase):
    def test_required_crypto_tables_exist(self) -> None:
        conn = fresh_db()
        try:
            names = {row[0] for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
        finally:
            conn.close()
        self.assertEqual(names & db.REQUIRED_TABLES, db.REQUIRED_TABLES)
        self.assertIn("instruments", names)
        self.assertIn("funding_rates", names)

    def test_six_guard_triggers_exist(self) -> None:
        conn = fresh_db()
        try:
            names = {row[0] for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='trigger'")}
        finally:
            conn.close()
        self.assertEqual(len(names), 6)
        self.assertIn("trg_power_off_guard", names)

    def test_seed_has_one_power_off_row(self) -> None:
        conn = fresh_db()
        try:
            row = conn.execute(
                "SELECT app_power_state, shutdown_clean FROM system_state"
                " WHERE id = 1").fetchone()
        finally:
            conn.close()
        self.assertEqual(row, ("POWER_OFF", 0))


class CurrencyContract(unittest.TestCase):
    def test_every_financial_column_has_an_atomic_suffix(self) -> None:
        conn = fresh_db()
        try:
            rows = list(columns(conn))
        finally:
            conn.close()
        financial = [
            (table, column, declared) for table, column, declared in rows
            if "rate" not in column.lower()
            and not column.lower().endswith("_at")
            and any(word in column.lower() for word in db.CURRENCY_WORDS)
        ]
        self.assertTrue(financial)
        self.assertTrue(any(column.endswith("_micro_usdt")
                            for _, column, _ in financial))
        for table, column, declared in financial:
            self.assertTrue(
                column.endswith(db.ATOMIC_SUFFIXES), (table, column))
            self.assertIn("INT", declared.upper(), (table, column, declared))

    def test_no_real_columns(self) -> None:
        conn = fresh_db()
        try:
            rows = list(columns(conn))
        finally:
            conn.close()
        self.assertEqual(
            [(table, column) for table, column, declared in rows
             if declared.upper() == "REAL"], [])

    def test_btc_and_eth_instruments_are_accepted(self) -> None:
        conn = fresh_db()
        try:
            conn.execute(
                "INSERT INTO instruments (instrument_symbol, underlying,"
                " instrument_type, settlement_currency, tick_size_micro_usdt,"
                " strike_price_micro_usdt, lot_size, contract_multiplier,"
                " expiry_at) VALUES"
                " ('C-BTC-90000-261120','BTC','CALL','USDT',100000,"
                " 90000000000,1,1,'2026-11-26T08:00:00.000Z')")
            conn.execute(
                "INSERT INTO instruments (instrument_symbol, underlying,"
                " instrument_type, settlement_currency, tick_size_micro_usdt,"
                " strike_price_micro_usdt, lot_size, contract_multiplier,"
                " expiry_at) VALUES"
                " ('P-ETH-3200-261120','ETH','PUT','INR',100000,"
                " 3200000000,1,1,'2026-11-26T08:00:00.000Z')")
            count = conn.execute("SELECT COUNT(*) FROM instruments").fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(count, 2)

    def test_perp_cannot_have_expiry_or_strike(self) -> None:
        conn = fresh_db()
        try:
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO instruments (instrument_symbol, underlying,"
                    " instrument_type, settlement_currency, tick_size_micro_usdt,"
                    " strike_price_micro_usdt, lot_size, contract_multiplier,"
                    " expiry_at) VALUES"
                    " ('PERP-BTC','BTC','PERP','USDT',100000,1,1,1,"
                    " '2026-11-26T08:00:00.000Z')")
        finally:
            conn.close()

    def test_usdt_and_inr_cannot_mix_on_one_position(self) -> None:
        conn = fresh_db()
        try:
            conn.execute(
                "INSERT INTO positions (reference, instrument_symbol, underlying,"
                " instrument_type, settlement_currency, status, quantity,"
                " entry_price_micro_usdt) VALUES"
                " ('P-USDT','C-BTC-90000-261120','BTC','CALL','USDT','OPEN',1,"
                " 1000000)")
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO positions (reference, instrument_symbol,"
                    " underlying, instrument_type, settlement_currency, status,"
                    " quantity, entry_price_micro_usdt, entry_price_paise)"
                    " VALUES ('P-MIXED','C-BTC-90000-261120','BTC','CALL',"
                    " 'USDT','OPEN',1,1000000,100)")
        finally:
            conn.close()

    def test_usdt_ledger_entry_is_accepted(self) -> None:
        conn = fresh_db()
        try:
            conn.execute(
                "INSERT INTO ledger_entries (entry_type, currency,"
                " amount_micro_usdt, balance_after_micro_usdt, description)"
                " VALUES ('TEST','USDT',2500000000,2500000000,'funding')")
            row = conn.execute(
                "SELECT amount_micro_usdt, amount_paise FROM ledger_entries"
            ).fetchone()
        finally:
            conn.close()
        self.assertEqual(row, (2500000000, None))

    def test_funding_rate_is_unique_per_cycle(self) -> None:
        conn = fresh_db()
        try:
            conn.execute(
                "INSERT INTO funding_rates (instrument_symbol, funding_at,"
                " funding_rate_e8, mark_price_micro_usdt, index_price_micro_usdt)"
                " VALUES ('PERP-BTC','2026-11-19T08:00:00.000Z',10000,"
                " 90000000000,90000000000)")
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO funding_rates (instrument_symbol, funding_at,"
                    " funding_rate_e8) VALUES"
                    " ('PERP-BTC','2026-11-19T08:00:00.000Z',10000)")
        finally:
            conn.close()


class TimestampContract(unittest.TestCase):
    def test_defaults_are_iso8601_utc(self) -> None:
        pattern = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$")
        conn = fresh_db()
        try:
            stamp = conn.execute(
                "SELECT updated_at FROM system_state WHERE id = 1").fetchone()[0]
            conn.execute(
                "INSERT INTO ledger_entries (entry_type, amount_paise,"
                " balance_after_paise, description) VALUES ('T', 1, 1, 'x')")
            ledger_stamp = conn.execute(
                "SELECT created_at FROM ledger_entries").fetchone()[0]
        finally:
            conn.close()
        self.assertRegex(stamp, pattern)
        self.assertRegex(ledger_stamp, pattern)


class IntegrityRules(unittest.TestCase):
    def test_closed_requires_timestamp(self) -> None:
        conn = fresh_db()
        try:
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO positions (reference, status, quantity)"
                    " VALUES ('P-X', 'CLOSED', 1)")
        finally:
            conn.close()

    def test_quantity_cannot_be_negative(self) -> None:
        conn = fresh_db()
        try:
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO positions (reference, status, quantity)"
                    " VALUES ('P-N', 'OPEN', -1)")
        finally:
            conn.close()

    def test_power_state_check_constraint(self) -> None:
        conn = fresh_db()
        try:
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    "UPDATE system_state SET app_power_state = 'RUNNING'"
                    " WHERE id = 1")
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()
