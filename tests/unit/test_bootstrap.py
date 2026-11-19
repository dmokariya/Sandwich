"""Unit tests for deterministic paper, oracle and FX bootstrap."""
from __future__ import annotations

import datetime as dt
import pathlib
import tempfile
import unittest
from decimal import Decimal

from app import db
from app.adapters.delta_client import Ticker
from app.engine import bootstrap

UTC = dt.timezone.utc
NOW = dt.datetime(2026, 11, 19, 12, 0, 0, tzinfo=UTC)


def ticker(symbol, mark, index=100_000_000, delta=Decimal("0.5"),
           vega=1_000_000, stamp="2026-11-19T11:59:58.000Z"):
    return Ticker(
        symbol=symbol, mark_price_micro_usdt=mark,
        index_price_micro_usdt=index, best_bid_micro_usdt=None,
        best_ask_micro_usdt=None, timestamp=stamp, delta=delta,
        vega_micro_usdt=vega, iv=Decimal("0.6"))


class BootstrapTests(unittest.TestCase):
    def setUp(self) -> None:
        self._raw = tempfile.TemporaryDirectory()
        self.conn = db.initialise(pathlib.Path(self._raw.name) / "sandwich.db")

    def tearDown(self) -> None:
        self.conn.close()
        self._raw.cleanup()

    def add_position(self, reference="P1", trade_id="T1", side="BUY",
                     entry=1_000_000, fees=0, status="OPEN"):
        self.conn.execute(
            "INSERT INTO positions (reference, trade_id, instrument_symbol,"
            " underlying, instrument_type, settlement_currency,"
            " contract_multiplier, status, quantity, entry_price_micro_usdt,"
            " fees_micro_usdt, funding_micro_usdt, metadata_json, opened_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (reference, trade_id, "C-BTC-100000", "BTC", "CALL", "USDT",
             100_000_000, status, 1, entry, fees, 0,
             '{"strategy_id":"STRAT-01","side":"%s",'
             '"contract_multiplier_e8":100000000}' % side,
             "2026-11-19T11:00:00.000Z"))

    def test_account_seeds_ten_thousand_usdt_once(self):
        first = bootstrap.ensure_account(self.conn, NOW)
        second = bootstrap.ensure_account(self.conn, NOW)
        self.assertEqual(first, 10_000_000_000)
        self.assertEqual(second, first)
        count = self.conn.execute(
            "SELECT COUNT(*) FROM account_balances").fetchone()[0]
        self.assertEqual(count, 1)

    def test_fx_rate_reads_config_and_falls_back(self):
        self.assertEqual(
            bootstrap.usdt_inr_reference_rate_paise(self.conn), 8_850)
        self.conn.execute(
            "UPDATE system_config SET config_value='9000'"
            " WHERE config_key='USDT_INR_REFERENCE_RATE_PAISE'")
        self.assertEqual(
            bootstrap.usdt_inr_reference_rate_paise(self.conn), 9_000)
        self.conn.execute("DELETE FROM system_config")
        self.assertEqual(
            bootstrap.usdt_inr_reference_rate_paise(self.conn), 8_850)

    def test_empty_portfolio_is_valid_and_fully_capitalised(self):
        portfolio = bootstrap.build_portfolio(self.conn, {}, NOW)
        self.assertIsNotNone(portfolio)
        self.assertEqual(portfolio.wallet_balance_atomic, 10_000_000_000)
        self.assertEqual(portfolio.current_equity_atomic, 10_000_000_000)
        self.assertEqual(portfolio.equity_start_of_day_atomic,
                         10_000_000_000)
        self.assertEqual(portfolio.peak_equity_atomic, 10_000_000_000)
        self.assertEqual(portfolio.margin_committed_atomic, 0)
        self.assertEqual(portfolio.open_positions_count, 0)

    def test_open_position_contributes_pnl_margin_delta_and_tail(self):
        bootstrap.ensure_account(self.conn, NOW)
        self.add_position()
        self.conn.execute(
            "INSERT INTO trade_risk (trade_id, margin_requirement_micro_usdt,"
            " r_contract_micro_usdt) VALUES ('T1', 2000000, 4000000)")
        tickers = {"C-BTC-100000": ticker("C-BTC-100000", 1_250_000)}
        portfolio = bootstrap.build_portfolio(self.conn, tickers, NOW)
        self.assertIsNotNone(portfolio)
        self.assertEqual(portfolio.unrealized_pnl_atomic, 250_000)
        self.assertEqual(portfolio.current_equity_atomic, 10_000_250_000)
        self.assertEqual(portfolio.margin_committed_atomic, 2_000_000)
        self.assertEqual(portfolio.open_positions_count, 1)
        self.assertEqual(
            portfolio.open_positions_by_strategy["STRAT-01"], 1)
        self.assertEqual(portfolio.net_delta_by_underlying["BTC"],
                         Decimal("0.5"))
        self.assertEqual(portfolio.net_vega_micro_usdt, 1_000_000)
        self.assertEqual(portfolio.tail_risk_by_underlying["BTC"], 4_000_000)

    def test_sell_position_inverts_mark_pnl_and_delta(self):
        bootstrap.ensure_account(self.conn, NOW)
        self.add_position(side="SELL")
        self.conn.execute(
            "INSERT INTO trade_risk (trade_id, margin_requirement_micro_usdt,"
            " r_contract_micro_usdt) VALUES ('T1', 0, 0)")
        portfolio = bootstrap.build_portfolio(
            self.conn, {"C-BTC-100000": ticker("C-BTC-100000", 900_000)}, NOW)
        self.assertIsNotNone(portfolio)
        self.assertEqual(portfolio.unrealized_pnl_atomic, 100_000)
        self.assertEqual(portfolio.net_delta_by_underlying["BTC"],
                         Decimal("-0.5"))

    def test_missing_mark_or_risk_register_fails_closed(self):
        bootstrap.ensure_account(self.conn, NOW)
        self.add_position()
        self.assertIsNone(bootstrap.build_portfolio(self.conn, {}, NOW))
        self.conn.execute(
            "INSERT INTO trade_risk (trade_id, margin_requirement_micro_usdt,"
            " r_contract_micro_usdt) VALUES ('T1', 0, 0)")
        self.assertIsNone(bootstrap.build_portfolio(self.conn, {}, NOW))
        losing = bootstrap.build_portfolio(
            self.conn, {"C-BTC-100000": ticker("C-BTC-100000", 900_000)}, NOW)
        self.assertIsNotNone(losing)
        self.assertLess(losing.unrealized_pnl_atomic, 0)

    def test_daily_snapshot_is_stable_within_the_day(self):
        first = bootstrap.build_portfolio(self.conn, {}, NOW)
        later = bootstrap.build_portfolio(
            self.conn, {}, NOW + dt.timedelta(hours=4))
        self.assertEqual(first.equity_start_of_day_atomic,
                         later.equity_start_of_day_atomic)
        rows = self.conn.execute(
            "SELECT COUNT(*) FROM account_equity_snapshots").fetchone()[0]
        self.assertEqual(rows, 1)

    def test_oracle_uses_underlying_mark_index_and_age(self):
        tickers = {"BTCUSD": ticker("BTCUSD", 100_100_000, 100_000_000)}
        oracle = bootstrap.build_oracle(tickers, "BTC", NOW)
        self.assertIsNotNone(oracle)
        self.assertEqual(oracle.mark_price_micro_usdt, 100_100_000)
        self.assertEqual(oracle.index_price_micro_usdt, 100_000_000)
        self.assertEqual(oracle.age_seconds, Decimal("2.0"))

    def test_oracle_veto_inputs_and_missing_feed_fail_closed(self):
        stale = {"BTCUSD": ticker(
            "BTCUSD", 100_000_000, 100_000_000,
            stamp="2026-11-19T11:59:00.000Z")}
        oracle = bootstrap.build_oracle(stale, "BTC", NOW)
        self.assertIsNotNone(oracle)
        self.assertGreater(oracle.age_seconds, Decimal("5"))
        self.assertIsNone(bootstrap.build_oracle({}, "BTC", NOW))
        zero = {"BTCUSD": ticker(
            "BTCUSD", 0, 100_000_000, stamp="2026-11-19T11:59:59.000Z")}
        self.assertIsNone(bootstrap.build_oracle(zero, "BTC", NOW))
        self.assertIsNone(bootstrap.build_oracle(
            {"BTCUSD": ticker("BTCUSD", 1, 1, stamp="not-a-time")}, "BTC", NOW))


if __name__ == "__main__":
    unittest.main()
