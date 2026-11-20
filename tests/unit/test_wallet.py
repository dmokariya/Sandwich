"""Internal multi-currency wallet and INR conversion tests."""
from __future__ import annotations

import pathlib
import tempfile
import unittest
from decimal import Decimal

from app import db
from app.domain import venues, wallet


class WalletTests(unittest.TestCase):
    def setUp(self):
        self._raw = tempfile.TemporaryDirectory()
        self.conn = db.initialise(pathlib.Path(self._raw.name) / "sandwich.db")
        wallet.ensure_wallets(self.conn)

    def tearDown(self):
        self.conn.close()
        self._raw.cleanup()

    def test_initial_split_is_internal_and_totals_ten_thousand(self):
        total = sum(wallet.balance(self.conn, exchange, "USDT")
                    for exchange in wallet.DEFAULT_EXCHANGES)
        self.assertEqual(total, 10_000_000_000)
        self.assertEqual(wallet.balance(self.conn, venues.DELTA, "USDT"),
                         4_000_000_000)
        rows = self.conn.execute(
            "SELECT COUNT(*) FROM wallet_ledger WHERE reference LIKE"
            " 'paper-allocation:%'").fetchone()[0]
        self.assertEqual(rows, 3)

    def test_transfer_and_conversion_are_auditable(self):
        before = wallet.balance(self.conn, venues.DELTA, "USDT")
        source, target = wallet.transfer(
            self.conn, venues.DELTA, venues.BINANCE_SPOT, "USDT",
            500_000_000, "test-transfer")
        self.assertEqual(source, before - 500_000_000)
        self.assertEqual(target, 3_500_000_000)
        paise = wallet.convert_usdt_to_inr(
            self.conn, venues.DELTA, 100_000_000, 8_850, "test-fx")
        self.assertEqual(paise, 885_000)
        self.assertEqual(wallet.balance(self.conn, venues.DELTA, "INR"), 885_000)
        conversion = self.conn.execute(
            "SELECT from_currency,to_currency,amount_to_paise,rate_e8"
            " FROM fx_conversions WHERE reference='test-fx'").fetchone()
        self.assertEqual(tuple(conversion), ("USDT", "INR", 885_000, 8_850_000_000))
        back = wallet.convert_inr_to_usdt(
            self.conn, venues.DELTA, 885_000, 8_850, "test-fx-back")
        self.assertEqual(back, 100_000_000)

    def test_insufficient_balance_fails_closed(self):
        with self.assertRaises(wallet.WalletError):
            wallet.post(self.conn, venues.DELTA, "USDT", "TEST",
                        -99_000_000_000)
        with self.assertRaises(wallet.WalletError):
            wallet.convert_usdt_to_inr(
                self.conn, venues.DELTA, 99_000_000_000, 8_850)

    def test_consolidated_valuation_in_inr(self):
        # 4,000 USDT + 3,000 + 3,000 = 10,000 USDT at 88.50 = 885,000 INR.
        value = wallet.consolidated_valuation(
            self.conn, {}, 8_850)
        self.assertEqual(value["total_paise"], 88_500_000)
        self.assertEqual(value["missing_marks"], [])

    def test_ledger_is_append_only(self):
        with self.assertRaises(Exception):
            self.conn.execute("UPDATE wallet_ledger SET delta_units=0")
        with self.assertRaises(Exception):
            self.conn.execute("DELETE FROM wallet_ledger")


if __name__ == "__main__":
    unittest.main()


class InrAllocationTests(unittest.TestCase):
    def test_ten_lakh_inr_paper_allocation_and_reconciliation(self):
        raw = tempfile.TemporaryDirectory()
        path = pathlib.Path(raw.name) / "sandwich.db"
        conn = db.initialise(path)
        from app.engine import bootstrap
        bootstrap.ensure_account(conn)
        try:
            wallet.ensure_wallets(conn)
            wallet.ensure_inr_allocation(conn, venues.DELTA)
            wallet.sync_account_mirror(conn, 8_850)
            self.assertEqual(
                wallet.balance(conn, venues.DELTA, "INR"), 100_000_000)
            report = wallet.reconciliation(conn, 8_850)
            self.assertTrue(report["reconciled"], report)
            self.assertEqual(report["account_difference_micro_usdt"], 0)
            # Idempotent allocation is not duplicated.
            wallet.ensure_inr_allocation(conn, venues.DELTA)
            self.assertEqual(
                wallet.balance(conn, venues.DELTA, "INR"), 100_000_000)
        finally:
            conn.close()
            raw.cleanup()
