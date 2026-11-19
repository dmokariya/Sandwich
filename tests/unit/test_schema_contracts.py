"""Schema contracts: crypto instruments, integer scales, triggers, UTC time."""
from __future__ import annotations

import datetime as dt
import pathlib
import re
import sqlite3
import tempfile
import unittest

from app import db

ROOT = pathlib.Path(__file__).resolve().parents[2]
SCHEMA = ROOT / "db" / "migrations" / "001_schema.sql"
SCHEMA_002 = ROOT / "db" / "migrations" / "002_crypto_ledger.sql"
SCHEMA_004 = ROOT / "db" / "migrations" / "004_engine_expansion.sql"
SEED = ROOT / "db" / "seeds" / "001_reference_data.sql"


def fresh_db() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA.read_text(encoding="utf-8"))
    conn.executescript(SCHEMA_002.read_text(encoding="utf-8"))
    conn.executescript(SCHEMA_004.read_text(encoding="utf-8"))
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

    def test_required_guard_triggers_exist(self) -> None:
        conn = fresh_db()
        try:
            names = {row[0] for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='trigger'")}
        finally:
            conn.close()
        self.assertEqual(db.REQUIRED_TRIGGERS - names, set())
        self.assertIn("trg_power_off_guard", names)
        self.assertIn("trg_candle_cap", names)
        self.assertIn("trg_score_events_no_update", names)

    def test_phase2_seeds_exactly_120_buckets(self) -> None:
        conn = fresh_db()
        try:
            row = conn.execute(
                "SELECT COUNT(*), COUNT(DISTINCT strategy_id),"
                " COUNT(DISTINCT regime_id), SUM(experience_score),"
                " SUM(wins_counter), SUM(losses_counter)"
                " FROM strategy_regime_matrix").fetchone()
        finally:
            conn.close()
        self.assertEqual(row[:3], (120, 20, 6))
        self.assertEqual(row[3:], (0, 0, 0))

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
            and "version" not in column.lower()
            and not column.lower().endswith(("_at", "_ms", "_seconds", "_bytes", "_count"))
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


class Phase2LedgerTests(unittest.TestCase):
    def test_score_events_trade_id_is_unique(self) -> None:
        conn = fresh_db()
        try:
            values = ("trade-1", "STRAT-01", "REG-01", "WIN", 10, 100, 10000)
            conn.execute(
                "INSERT INTO score_events (trade_id, strategy_id, regime_id,"
                " outcome, score_delta, net_pnl_micro_usdt, r_multiple_x10000)"
                " VALUES (?,?,?,?,?,?,?)", values)
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO score_events (trade_id, strategy_id, regime_id,"
                    " outcome, score_delta, net_pnl_micro_usdt, r_multiple_x10000)"
                    " VALUES (?,?,?,?,?,?,?)", values)
        finally:
            conn.close()

    def test_candle_horizon_rejects_older_than_seven_days(self) -> None:
        conn = fresh_db()
        old = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=8)).strftime(
            "%Y-%m-%dT%H:%M:%S.000Z")
        try:
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO market_candles (instrument_symbol, underlying,"
                    " candle_open_at, open_micro_usdt, high_micro_usdt,"
                    " low_micro_usdt, close_micro_usdt, volume_micro_usdt)"
                    " VALUES ('BTCUSD','BTC',?,100,110,90,105,1)", (old,))
        finally:
            conn.close()

    def test_candle_cap_keeps_latest_2016(self) -> None:
        conn = fresh_db()
        now = dt.datetime.now(dt.timezone.utc)
        try:
            for i in range(2017):
                stamp = (now - dt.timedelta(seconds=2016 - i)).strftime(
                    "%Y-%m-%dT%H:%M:%S.000Z")
                conn.execute(
                    "INSERT INTO market_candles (instrument_symbol, underlying,"
                    " candle_open_at, open_micro_usdt, high_micro_usdt,"
                    " low_micro_usdt, close_micro_usdt, volume_micro_usdt)"
                    " VALUES ('BTCUSD','BTC',?,100,110,90,105,1)", (stamp,))
            row = conn.execute(
                "SELECT COUNT(*), MIN(candle_open_at) FROM market_candles"
                " WHERE instrument_symbol='BTCUSD'").fetchone()
        finally:
            conn.close()
        self.assertEqual(row[0], 2016)
        self.assertNotEqual(row[1], (now - dt.timedelta(seconds=2016)).strftime(
            "%Y-%m-%dT%H:%M:%S.000Z"))

    def test_phase2_migration_is_additive_and_preserves_rows(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            path = pathlib.Path(raw) / "sandwich.db"
            conn = db.connect(path)
            conn.executescript(SCHEMA.read_text(encoding="utf-8"))
            conn.executescript(SEED.read_text(encoding="utf-8"))
            conn.execute(
                "INSERT INTO positions (reference, status, quantity)"
                " VALUES ('legacy-1','OPEN',1)")
            conn.close()

            # First boot applies 002 to the 001-only database.
            conn = db.initialise(path)
            try:
                position = conn.execute(
                    "SELECT COUNT(*) FROM positions WHERE reference='legacy-1'"
                ).fetchone()[0]
                buckets = conn.execute(
                    "SELECT COUNT(*) FROM strategy_regime_matrix").fetchone()[0]
                conn.execute(
                    "UPDATE strategy_regime_matrix SET experience_score = 7,"
                    " wins_counter = 3 WHERE strategy_id='STRAT-01'"
                    " AND regime_id='REG-01'")
            finally:
                conn.close()

            # A second boot must not reset the bucket or the legacy row.
            conn = db.initialise(path)
            try:
                position = conn.execute(
                    "SELECT COUNT(*) FROM positions WHERE reference='legacy-1'"
                ).fetchone()[0]
                bucket = conn.execute(
                    "SELECT experience_score, wins_counter"
                    " FROM strategy_regime_matrix"
                    " WHERE strategy_id='STRAT-01' AND regime_id='REG-01'"
                ).fetchone()
                buckets = conn.execute(
                    "SELECT COUNT(*) FROM strategy_regime_matrix").fetchone()[0]
            finally:
                conn.close()
        self.assertEqual(position, 1)
        self.assertEqual(tuple(bucket), (7, 3))
        self.assertEqual(buckets, 120)

    def test_tax_and_fx_are_append_only(self) -> None:
        conn = fresh_db()
        try:
            conn.execute(
                "INSERT INTO tax_reserve_entries (trade_id, currency,"
                " amount_micro_usdt, rate_e8) VALUES ('t-1','USDT',1000,1000000)")
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    "UPDATE tax_reserve_entries SET amount_micro_usdt=2000")
            conn.execute(
                "INSERT INTO fx_conversions (conversion_id, from_currency,"
                " to_currency, rate_e8, amount_from_micro_usdt, amount_to_paise)"
                " VALUES ('fx-1','USDT','INR',8500000000,1000000,8500)")
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    "UPDATE fx_conversions SET rate_e8=1")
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
