"""Constitution Annex A must agree with the code and the database."""
from __future__ import annotations

import pathlib
import sqlite3
import tempfile
import unittest

from app import db
from app.domain import universe

ROOT = pathlib.Path(__file__).resolve().parents[2]
REGISTER = {"BTC", "ETH", "SOL", "XRP"}


class RegisterTests(unittest.TestCase):
    def test_code_register_is_frozen(self) -> None:
        self.assertEqual(set(universe.OPTION_UNDERLYINGS), {"BTC", "ETH"})
        self.assertEqual(set(universe.HEDGE_UNDERLYINGS), REGISTER)
        self.assertEqual(set(universe.UNDERLYINGS), REGISTER)
        self.assertEqual(set(universe.PERPETUAL_SYMBOLS.values()),
                         {"BTCUSD", "ETHUSD", "SOLUSD", "XRPUSD"})

    def test_no_module_hardcodes_a_narrower_universe(self) -> None:
        offenders = []
        for path in (ROOT / "app").rglob("*.py"):
            text = path.read_text(encoding="utf-8")
            for needle in ('frozenset({"BTC", "ETH"})',
                           'frozenset({"BTC","ETH"})',
                           'in ("BTC", "ETH")',
                           'not in ("BTC", "ETH")'):
                if needle in text and path.name != "universe.py":
                    offenders.append("{0}: {1}".format(
                        path.relative_to(ROOT), needle))
        self.assertEqual(offenders, [])

    def test_annex_a_lists_every_register_member(self) -> None:
        text = (ROOT / "SANDWICH_CONSTITUTION.md").read_text(encoding="utf-8")
        annex = text.split("## ANNEX A", 1)
        self.assertEqual(len(annex), 2, "Annex A is missing")
        body = annex[1].split("## AMENDMENT", 1)[0]
        for underlying in ("BTC", "ETH", "SOL", "XRP"):
            self.assertIn("| {0} |".format(underlying), body)
        # XAUT is listed but explicitly outside the authorised register.
        self.assertIn("XAUT", body)
        self.assertNotIn("XAUT", universe.UNDERLYINGS)

    def test_schema_document_owns_the_register(self) -> None:
        text = (ROOT / "DATABASE_SCHEMA.md").read_text(encoding="utf-8")
        # Nine NOT NULL forms: 001 (3), the 003 rebuild (3) and the 004
        # expansion tables (signal_events, market_assessments,
        # instrument_capabilities). Positions carries the nullable form in
        # both 001 and 003.
        self.assertEqual(
            text.count(
                "CHECK (underlying IN ('BTC', 'ETH', 'SOL', 'XRP'))"), 9)
        self.assertEqual(
            text.count(
                "underlying IS NULL OR underlying IN "
                "('BTC', 'ETH', 'SOL', 'XRP')"), 2)

    def test_generated_migration_is_transactional(self) -> None:
        sql = (ROOT / "db" / "migrations" /
               "003_underlying_check.sql").read_text(encoding="utf-8")
        self.assertIn("BEGIN IMMEDIATE;", sql)
        self.assertTrue(sql.rstrip().endswith("COMMIT;"))
        self.assertEqual(
            sql.count("CHECK (underlying IN ('BTC', 'ETH', 'SOL', 'XRP'))"), 3)
        for trigger in ("trg_position_transition", "trg_candle_horizon",
                        "trg_candle_cap"):
            self.assertIn("CREATE TRIGGER IF NOT EXISTS " + trigger, sql)


class DatabaseRegisterTests(unittest.TestCase):
    def setUp(self) -> None:
        self._raw = tempfile.TemporaryDirectory()
        self.conn = db.initialise(
            pathlib.Path(self._raw.name) / "sandwich.db")

    def tearDown(self) -> None:
        self.conn.close()
        self._raw.cleanup()

    def test_every_register_table_accepts_sol_and_xrp(self) -> None:
        for table in db.REGISTER_TABLES:
            row = self.conn.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name=?",
                (table,)).fetchone()
            self.assertIsNotNone(row, table)
            self.assertIn("'SOL'", row[0], table)
            self.assertIn("'XRP'", row[0], table)

    def test_database_still_rejects_an_unauthorised_underlying(self) -> None:
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute(
                "INSERT INTO instruments (instrument_symbol, underlying,"
                " instrument_type, settlement_currency, tick_size_micro_usdt,"
                " lot_size, contract_multiplier, is_active)"
                " VALUES ('DOGEUSD','DOGE','PERP','USDT',1000,1,100000000,1)")

    def test_sol_hedge_row_can_be_stored(self) -> None:
        self.conn.execute(
            "INSERT INTO instruments (instrument_symbol, underlying,"
            " instrument_type, settlement_currency, tick_size_micro_usdt,"
            " lot_size, contract_multiplier, is_active)"
            " VALUES ('SOLUSD','SOL','PERP','USDT',1000,1,100000000,1)")
        count = self.conn.execute(
            "SELECT COUNT(*) FROM instruments WHERE underlying='SOL'").fetchone()
        self.assertEqual(count[0], 1)

    def test_widening_guard_covers_every_table(self) -> None:
        self.assertFalse(db.universe_widening_needed(self.conn))


if __name__ == "__main__":
    unittest.main()
