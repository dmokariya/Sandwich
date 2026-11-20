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


class FullReconciliationTests(unittest.TestCase):
    """Cash, TDS, option intrinsic marks and NAV must reconcile exactly."""

    def setUp(self):
        self._raw = tempfile.TemporaryDirectory()
        self.conn = db.initialise(pathlib.Path(self._raw.name) / "sandwich.db")
        from app.engine import bootstrap
        bootstrap.ensure_account(self.conn)
        wallet.ensure_wallets(self.conn)
        wallet.sync_account_mirror(self.conn, 8_850)
        self.rate = 8_850

    def tearDown(self):
        self.conn.close()
        self._raw.cleanup()

    def test_mirror_keeps_usdt_and_inr_separate(self):
        raw = tempfile.TemporaryDirectory()
        path = pathlib.Path(raw.name) / "sandwich.db"
        conn = db.initialise(path)
        from app.engine import bootstrap
        bootstrap.ensure_account(conn)
        try:
            wallet.ensure_wallets(conn)
            wallet.ensure_inr_allocation(conn, venues.DELTA)
            wallet.sync_account_mirror(conn, 8_850)
            usdt = conn.execute(
                "SELECT balance_micro_usdt FROM account_balances"
                " WHERE account_id = ? AND currency = 'USDT'",
                (wallet.PAPER_ACCOUNT,)).fetchone()[0]
            inr = conn.execute(
                "SELECT balance_paise FROM account_balances"
                " WHERE account_id = ? AND currency = 'INR'",
                (wallet.PAPER_ACCOUNT,)).fetchone()[0]
            self.assertEqual(usdt, 10_000_000_000)
            self.assertEqual(inr, 100_000_000)
            report = wallet.reconciliation(conn, 8_850)
            self.assertEqual(report["usdt_cash_micro_usdt"], usdt)
            self.assertEqual(report["inr_cash_paise"], inr)
            self.assertEqual(report["account_difference_micro_usdt"], 0)
            self.assertEqual(report["account_inr_difference_paise"], 0)
            self.assertEqual(report["wallet_cash_micro_usdt"],
                             usdt + 11_299_435_028)
            self.assertTrue(report["reconciled"], report)
        finally:
            conn.close()
            raw.cleanup()

    def test_closed_option_tds_and_open_option_intrinsic(self):
        closed_pnl = -5_000_760
        tds = 760
        self.conn.execute(
            "INSERT INTO positions (reference, trade_id, exchange,"
            " instrument_symbol, underlying, instrument_type,"
            " settlement_currency, status, quantity, contract_multiplier,"
            " entry_price_micro_usdt, exit_price_micro_usdt,"
            " fees_micro_usdt, pnl_micro_usdt, closed_at, metadata_json)"
            " VALUES ('c-p','c','DELTA_INDIA','C-BTC-62000','BTC','CALL',"
            " 'USDT','CLOSED',1,100000000,100000000,50000000,1000000,"
            " ?, '2026-11-20T01:00:00.000Z', '{}')",
            (closed_pnl + tds,))
        self.conn.execute(
            "INSERT INTO score_events (trade_id, strategy_id, regime_id,"
            " outcome, score_delta, net_pnl_micro_usdt)"
            " VALUES ('c','STRAT-01','REG-01','LOSS',-5,?)", (closed_pnl,))
        self.conn.execute(
            "INSERT INTO tax_reserve_entries (trade_id, currency,"
            " amount_micro_usdt, rate_e8, basis)"
            " VALUES ('c','USDT',?,1000000,'TDS_194S')", (tds,))
        wallet.post(self.conn, venues.DELTA, "USDT", "REALISED_PNL",
                    closed_pnl, "c")

        metadata = {
            "side": "BUY", "entry_fee_micro_usdt": 1_000_000,
            "entry_gst_micro_usdt": 180_000, "strategy_id": "STRAT-01",
        }
        import json
        self.conn.execute(
            "INSERT INTO positions (reference, trade_id, exchange,"
            " instrument_symbol, underlying, instrument_type,"
            " settlement_currency, strike_price_micro_usdt, status,"
            " quantity, contract_multiplier, entry_price_micro_usdt,"
            " fees_micro_usdt, metadata_json)"
            " VALUES ('o-p','o','DELTA_INDIA','C-BTC-62000','BTC','CALL',"
            " 'USDT',62000000000,'OPEN',1,100000000,100000000,1000000,?)",
            (json.dumps(metadata),))
        wallet.post(self.conn, venues.DELTA, "USDT", "ENTRY_FEE",
                    -1_180_000, "o")
        wallet.sync_account_mirror(self.conn, self.rate)

        report = wallet.reconciliation(
            self.conn, self.rate, underlying_marks={"BTC": 62_500_000_000})
        self.assertTrue(report["reconciled"], report)
        self.assertEqual(report["nav_difference_micro_usdt"], 0)
        self.assertEqual(report["score_vs_position_difference_micro_usdt"], 0)
        self.assertEqual(report["marks_missing"], [])

        # Without an underlying mark the option cannot be valued, so the
        # report must fail closed instead of inventing a premium.
        missing = wallet.reconciliation(self.conn, self.rate)
        self.assertFalse(missing["reconciled"])
        self.assertEqual(missing["marks_missing"], ["C-BTC-62000"])
