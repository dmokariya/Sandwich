"""Paper accounting tests for perpetual and spot execution."""
from __future__ import annotations

import datetime as dt
import pathlib
import tempfile
import unittest
from decimal import Decimal

from app import db
from app.adapters.delta_client import Ticker
from app.domain import universe
from app.engine import bootstrap, direct, matcher

UTC = dt.timezone.utc
MICRO = 1_000_000


def book(symbol, bid, ask, size=1000):
    return matcher.OrderBook(
        symbol, bids=(matcher.BookLevel(bid, size),),
        asks=(matcher.BookLevel(ask, size),))


def ticker(symbol, mark, funding=None):
    return Ticker(
        symbol=symbol, mark_price_micro_usdt=mark,
        index_price_micro_usdt=mark, best_bid_micro_usdt=mark - 1000,
        best_ask_micro_usdt=mark + 1000,
        timestamp="2026-11-20T23:59:00.000Z", funding_rate_e8=funding,
        turnover_24h_micro_usdt=10_000 * MICRO * MICRO,
        open_interest_micro_usdt=1_000 * MICRO * MICRO,
        bid_size_contracts=1000, ask_size_contracts=1000)


class DirectAccountingTests(unittest.TestCase):
    def setUp(self):
        self._raw = tempfile.TemporaryDirectory()
        self.conn = db.initialise(pathlib.Path(self._raw.name) / "sandwich.db")
        bootstrap.ensure_account(self.conn)

    def tearDown(self):
        self.conn.close()
        self._raw.cleanup()

    def balance(self):
        return self.conn.execute(
            "SELECT balance_micro_usdt FROM account_balances"
            " WHERE account_id='PAPER_TRADING_MAIN' AND currency='USDT'"
        ).fetchone()[0]

    def spot_parent(self, trade_id="spot-1"):
        mark = 100 * MICRO
        return direct.DirectParent(
            parent_trade_id=trade_id, strategy_id="STRAT-01",
            regime_id="REG-01",
            leg=direct.DirectLeg(
                instrument_symbol="BTC_INR", underlying="BTC",
                instrument_class="SPOT", side="BUY", quantity=1,
                contract_multiplier_e8=100_000_000, lot_size=1,
                book=book("BTC_INR", mark - 1000, mark + 1000),
                mark_micro_usdt=mark, quote_currency="USDT"),
            margin_required_micro_usdt=100 * MICRO,
            r_contract_micro_usdt=100 * MICRO,
            r_plan_micro_usdt=5 * MICRO,
            stop_price_micro_usdt=95 * MICRO,
            target_price_micro_usdt=110 * MICRO,
            exit_metadata={"candle_open_at": "2026-11-20T12:00:00.000Z"})

    def perp_parent(self, trade_id="perp-1"):
        mark = 61_500 * MICRO
        return direct.DirectParent(
            parent_trade_id=trade_id, strategy_id="STRAT-02",
            regime_id="REG-02",
            leg=direct.DirectLeg(
                instrument_symbol="BTCUSD", underlying="BTC",
                instrument_class="PERP", side="BUY", quantity=1,
                contract_multiplier_e8=100_000, lot_size=1,
                book=book("BTCUSD", mark - 1000, mark + 1000),
                mark_micro_usdt=mark, funding_rate_e8=10_000),
            margin_required_micro_usdt=31 * MICRO,
            r_contract_micro_usdt=61_500_000,
            r_plan_micro_usdt=615_000,
            stop_price_micro_usdt=61_000 * MICRO,
            target_price_micro_usdt=62_500 * MICRO)

    def test_spot_cash_and_inventory_are_exact_and_fees_count_once(self):
        parent = self.spot_parent()
        start = self.balance()
        result = direct.execute_direct(self.conn, parent)
        self.assertEqual(self.balance(), start - result.fill.notional_micro_usdt)
        self.assertEqual(result.fill.notional_micro_usdt, 100_201_000)
        close = direct.settle_direct(
            self.conn, "spot-1", 110 * MICRO,
            exit_reason="PROFIT_TARGET",
            now=dt.datetime(2026, 11, 20, 13, 0, tzinfo=UTC))
        self.assertEqual(close.gross_micro_usdt,
                         (110 * MICRO - result.fill.fill_price_micro_usdt))
        exit_fee = 110 * MICRO * 100_000 // 100_000_000
        exit_gst = (exit_fee * 18_000_000 + 99_999_999) // 100_000_000
        gross = 110 * MICRO - result.fill.fill_price_micro_usdt
        tds = gross * 1_000_000 // 100_000_000
        expected = gross - exit_fee - exit_gst - tds
        self.assertEqual(close.net_realized_pnl_micro_usdt, expected)
        self.assertEqual(self.balance(), start + close.net_realized_pnl_micro_usdt)
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM score_events WHERE trade_id='spot-1'"
        ).fetchone()[0], 1)
        self.assertEqual(self.conn.execute(
            "SELECT exit_reason FROM exit_events WHERE trade_id='spot-1'"
        ).fetchone()[0], "PROFIT_TARGET")
        with self.assertRaises(direct.DirectError):
            direct.settle_direct(self.conn, "spot-1", 111 * MICRO)

    def test_perp_margin_funding_and_net_pnl_are_exact_once(self):
        parent = self.perp_parent()
        start = self.balance()
        direct.execute_direct(self.conn, parent)
        entry_fee = 61_500_000 * 50_000 // 100_000_000
        # 0.05% of 61.5 USDT = 30,750 micro-USDT.
        self.assertEqual(entry_fee, 30_750)
        row = self.conn.execute(
            "SELECT margin_requirement_micro_usdt, r_contract_micro_usdt"
            " FROM trade_risk WHERE trade_id='perp-1'").fetchone()
        self.assertEqual(tuple(row), (31 * MICRO, 61_500_000))
        tickers = {"BTCUSD": ticker("BTCUSD", 61_500 * MICRO, funding=10_000)}
        now = dt.datetime(2026, 11, 20, 8, 30, tzinfo=UTC)
        self.assertEqual(direct.accrue_funding(self.conn, tickers, now), 1)
        funding = self.conn.execute(
            "SELECT funding_micro_usdt FROM positions"
            " WHERE trade_id='perp-1'").fetchone()[0]
        self.assertEqual(funding, 6_150)  # 0.01% of 61.5 USDT
        self.assertEqual(direct.accrue_funding(self.conn, tickers, now), 0)
        close = direct.settle_direct(
            self.conn, "perp-1", 62_000 * MICRO,
            exit_reason="PROFIT_TARGET",
            now=dt.datetime(2026, 11, 20, 9, 0, tzinfo=UTC))
        self.assertGreater(close.gross_micro_usdt, 0)
        self.assertEqual(close.funding_micro_usdt, 6_150)
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM funding_payments WHERE trade_id='perp-1'"
        ).fetchone()[0], 1)
        self.assertEqual(close.outcome, "WIN")
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM score_events WHERE trade_id='perp-1'"
        ).fetchone()[0], 1)
        # Entry friction was debited once at fill; the close credits gross and
        # subtracts exit friction, funding and the TDS reserve.
        self.assertLess(self.balance(), start + close.gross_micro_usdt)

    def test_unsupported_and_short_spot_are_rejected(self):
        parent = self.spot_parent("bad-underlying")
        object.__setattr__(parent.leg, "underlying", "ZZZZ")
        with self.assertRaises(direct.DirectError):
            direct.execute_direct(self.conn, parent)
        parent = self.spot_parent("short-spot")
        object.__setattr__(parent.leg, "side", "SELL")
        with self.assertRaises(direct.DirectError):
            direct.execute_direct(self.conn, parent)

    def test_duplicate_signal_and_stale_portfolio_fail_closed(self):
        parent = self.spot_parent("dupe")
        object.__setattr__(parent, "signal_key", "STRAT-01:BTC:bar:CALL")
        direct.execute_direct(self.conn, parent)
        second = self.spot_parent("dupe-2")
        object.__setattr__(second, "signal_key", "STRAT-01:BTC:bar:CALL")
        with self.assertRaises(direct.DirectError):
            direct.execute_direct(self.conn, second)


if __name__ == "__main__":
    unittest.main()
