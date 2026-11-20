"""Every registered strategy must resolve a real, executable candidate."""
from __future__ import annotations

import datetime as dt
import pathlib
import tempfile
import unittest
from decimal import Decimal
from unittest import mock

from app import db
from app.adapters.delta_client import Ticker
from app.domain import regimes, sentinel, strategies, triggers
from app.engine import pipeline

UTC = dt.timezone.utc
MICRO = 1_000_000
EXPIRIES = ("2026-11-21T12:00:00.000Z", "2026-12-01T12:00:00.000Z")
STRIKES = (97, 98, 99, 100, 101, 102, 103)


def now():
    return dt.datetime(2026, 11, 20, 12, 0, tzinfo=UTC)


def regime(strategy_id):
    return regimes.RegimeEvaluation(
        regime_id=strategies.get_strategy(strategy_id).eligible_regimes[0],
        regime_name="TEST", gate_matched="G3", bar_count=200,
        adx=Decimal(30), plus_di=Decimal(20), minus_di=Decimal(5),
        ema_20=Decimal(100), ema_slope=Decimal(1), atr_14=Decimal(10),
        atr_percentile=Decimal(50), bbw_percentile=Decimal(50),
        in_squeeze=False)


class EveryStrategyTests(unittest.TestCase):
    def setUp(self):
        self._raw = tempfile.TemporaryDirectory()
        self.conn = db.initialise(pathlib.Path(self._raw.name) / "sandwich.db")
        self.tickers = {}
        self.books = {}
        for expiry in EXPIRIES:
            for strike in STRIKES:
                for option_type, prefix in (("CALL", "C"), ("PUT", "P")):
                    symbol = "{0}-BTC-{1}-{2}".format(
                        prefix, strike * 1000,
                        expiry[2:4] + expiry[5:7] + expiry[8:10])
                    self.conn.execute(
                        "INSERT OR REPLACE INTO instruments"
                        " (instrument_symbol, underlying, instrument_type,"
                        " settlement_currency, quote_currency,"
                        " tick_size_micro_usdt, strike_price_micro_usdt,"
                        " lot_size, contract_multiplier, expiry_at, is_active)"
                        " VALUES (?,?,?,?,?,?,?,?,?,?,1)",
                        (symbol, "BTC", option_type, "USDT", "USDT", 100_000,
                         strike * MICRO, 1, 100_000, expiry))
                    self.tickers[symbol] = Ticker(
                        symbol=symbol, mark_price_micro_usdt=1_000_000,
                        index_price_micro_usdt=100 * MICRO,
                        best_bid_micro_usdt=990_000,
                        best_ask_micro_usdt=1_010_000,
                        timestamp="2026-11-20T11:59:59.000Z",
                        delta=Decimal("0.5"), vega_micro_usdt=1_000_000,
                        iv=Decimal("0.5"),
                        turnover_24h_micro_usdt=20_000_000_000_000,
                        open_interest_micro_usdt=3_000_000_000_000,
                        bid_size_contracts=1_000, ask_size_contracts=1_000)
                    self.books[symbol] = pipeline.matcher.OrderBook(
                        symbol,
                        bids=(pipeline.matcher.BookLevel(990_000, 1_000),),
                        asks=(pipeline.matcher.BookLevel(1_010_000, 1_000),))
        self.resolver = pipeline.ForwardProposalResolver(
            self.conn, tickers=self.tickers,
            directions={spec.strategy_id: "CALL"
                        for spec in strategies.STRATEGIES})
        self.resolver.current_time_utc = now()

    def tearDown(self):
        self.conn.close()
        self._raw.cleanup()

    def test_every_strategy_builds_a_candidate(self):
        permissive = triggers.TriggerSpec(("test",), (lambda view: True,))
        missing = []
        # This test covers structural resolvability for all twenty strategies;
        # the cost gate is exercised separately in test_cost_gate.py and
        # test_pipeline.py. The synthetic fixture premiums are deliberately
        # tiny, so neutralise the cost gate here.
        with mock.patch.object(pipeline.triggers, "trigger_for",
                               return_value=permissive), \
                mock.patch.object(
                    pipeline.matcher, "estimate_round_trip_friction",
                    return_value=0):
            for spec in strategies.STRATEGIES:
                proposals = self.resolver.resolve_candidate_proposals(
                    regime(spec.strategy_id), self.books,
                    sentinel.OracleState(100 * MICRO, 100 * MICRO,
                                         Decimal("1")),
                    [spec.strategy_id],
                    market_views={"BTC": object()})
                real = [p for p in proposals if p.strategy_id == spec.strategy_id]
                if not real:
                    missing.append((spec.strategy_id,
                                    self.resolver.drain_rejections()[-3:]))
        self.assertEqual(missing, [])
        self.assertEqual(len(strategies.STRATEGIES), 20)

    def test_every_strategy_has_an_executable_exit_policy(self):
        for spec in strategies.STRATEGIES:
            self.assertGreater(spec.exit_policy.stop_fraction, 0)
            self.assertGreater(spec.exit_policy.target_fraction, 0)
            stop, target = strategies.exit_amounts(spec, 1_000_000)
            self.assertGreater(stop, 0)
            self.assertLessEqual(stop, 1_000_000)
            self.assertGreater(target, 0)


if __name__ == "__main__":
    unittest.main()
