"""Schema contracts: tables, triggers, integer currency, UTC timestamps."""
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
    def test_all_six_tables_exist(self) -> None:
        conn = fresh_db()
        try:
            names = {row[0] for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
        finally:
            conn.close()
        self.assertEqual(names & db.REQUIRED_TABLES, db.REQUIRED_TABLES)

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
    def test_every_financial_column_is_integer_paise(self) -> None:
        conn = fresh_db()
        try:
            rows = list(columns(conn))
        finally:
            conn.close()
        financial = [
            (table, column, declared) for table, column, declared in rows
            if any(word in column.lower() for word in db.CURRENCY_WORDS)
        ]
        self.assertTrue(financial)
        for table, column, declared in financial:
            self.assertTrue(column.endswith("_paise"), (table, column))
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
