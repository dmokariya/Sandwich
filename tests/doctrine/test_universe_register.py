"""Constitution Annex A and the multi-venue register must agree."""
from __future__ import annotations

import pathlib
import sqlite3
import tempfile
import unittest

from app import db
from app.domain import universe

ROOT = pathlib.Path(__file__).resolve().parents[2]
SEED = {"BTC", "ETH", "SOL", "XRP"}


class RegisterTests(unittest.TestCase):
    def test_code_register_is_dynamic_but_seeded(self) -> None:
        self.assertEqual(set(universe.OPTION_UNDERLYINGS), {"BTC", "ETH"})
        self.assertTrue(SEED.issubset(set(universe.UNDERLYINGS)))
        self.assertIn("BNB", universe.UNDERLYINGS)
        self.assertIsNone(universe.normalize_underlying("NOT_A_REAL_ASSET_X"))
        self.assertEqual(universe.register_asset("TESTASSET", "unit-test"),
                         "TESTASSET")
        self.assertEqual(universe.normalize_underlying("testasset"),
                         "TESTASSET")
        universe.DISCOVERED_ASSETS.discard("TESTASSET")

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

    def test_annex_a_lists_every_seed_member(self) -> None:
        text = (ROOT / "SANDWICH_CONSTITUTION.md").read_text(encoding="utf-8")
        annex = text.split("## ANNEX A", 1)
        self.assertEqual(len(annex), 2, "Annex A is missing")
        body = annex[1].split("## AMENDMENT", 1)[0]
        for underlying in ("BTC", "ETH", "SOL", "XRP"):
            self.assertIn("| {0} |".format(underlying), body)
        self.assertIn("XAUT", body)
        self.assertNotIn("XAUT", universe.UNDERLYINGS)

    def test_schema_document_owns_the_dynamic_shape(self) -> None:
        text = (ROOT / "DATABASE_SCHEMA.md").read_text(encoding="utf-8")
        self.assertIn("dynamic_universe_v3", text)
        self.assertIn("exchange", text)
        self.assertIn("FUTURE", text)
        # The old four-asset CHECK may only survive in migration 005's
        # detection prose, never as an executable storage constraint.
        self.assertEqual(
            text.count("CHECK (underlying IN ('BTC', 'ETH', 'SOL', 'XRP'))"), 0)

    def test_generated_migration_is_transactional_and_multi_venue(self) -> None:
        sql = (ROOT / "db" / "migrations" /
               "003_underlying_check.sql").read_text(encoding="utf-8")
        self.assertIn("BEGIN IMMEDIATE;", sql)
        self.assertTrue(sql.rstrip().endswith("COMMIT;"))
        self.assertIn("dynamic_universe_v3", sql)
        self.assertIn("exchange", sql)
        self.assertIn("'FUTURE'", sql)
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

    def test_every_register_table_has_multi_venue_columns(self) -> None:
        for table in db.REGISTER_TABLES:
            row = self.conn.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name=?",
                (table,)).fetchone()
            self.assertIsNotNone(row, table)
            self.assertIn("exchange", row[0], table)
        instruments = self.conn.execute(
            "SELECT sql FROM sqlite_master WHERE name='instruments'"
        ).fetchone()[0]
        self.assertIn("dynamic_universe_v3", instruments)
        self.assertIn("'FUTURE'", instruments)

    def test_discovered_asset_can_be_stored_and_unregistered_rejected(self) -> None:
        self.conn.execute(
            "INSERT INTO instruments (instrument_symbol, exchange, underlying,"
            " instrument_type, settlement_currency, quote_currency,"
            " tick_size_micro_usdt, lot_size, contract_multiplier, is_active)"
            " VALUES ('BINANCE_SPOT:BNBUSDT','BINANCE_SPOT','BNB','SPOT',"
            " 'USDT','USDT',1000,1,1,1)")
        count = self.conn.execute(
            "SELECT COUNT(*) FROM instruments WHERE underlying='BNB'").fetchone()
        self.assertEqual(count[0], 1)
        self.assertIsNone(universe.normalize_underlying("NEVERLISTED"))

    def test_seed_wallets_exist(self) -> None:
        from app.domain import wallet
        wallet.ensure_wallets(self.conn)
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM wallet_balances").fetchone()[0], 6)


if __name__ == "__main__":
    unittest.main()
