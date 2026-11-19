"""Unit tests for the 50-trade ceiling and tiered candidate dispatch."""
from __future__ import annotations

import datetime as dt
import pathlib
import tempfile
import unittest
from decimal import Decimal

from app import db
from app.adapters.delta_client import Ticker
from app.domain import regimes, sentinel
from app.engine import matcher, pipeline, scorecard


UTC = dt.timezone.utc


def now():
    return dt.datetime.now(UTC).replace(microsecond=0)


def regime(regime_id="REG-01"):
    return regimes.RegimeEvaluation(
        regime_id=regime_id, regime_name="STRONG_BULL_TREND",
        gate_matched="G3", bar_count=200, adx=Decimal(30),
        plus_di=Decimal(20), minus_di=Decimal(5), ema_20=Decimal(100),
        ema_slope=Decimal(1), atr_14=Decimal(10),
        atr_percentile=Decimal(50), bbw_percentile=Decimal(50),
        in_squeeze=False)


def portfolio(**overrides):
    values = dict(
        equity_start_of_day_atomic=100_000_000,
        current_equity_atomic=100_000_000,
        peak_equity_atomic=100_000_000,
        realized_pnl_atomic=0, unrealized_pnl_atomic=0,
        margin_committed_atomic=0, wallet_balance_atomic=100_000_000,
        open_positions_count=0, open_positions_by_strategy={},
        net_delta_by_underlying={}, tail_risk_by_underlying={},
        net_vega_micro_usdt=0)
    values.update(overrides)
    return sentinel.PortfolioState(**values)


def oracle():
    return sentinel.OracleState(
        mark_price_micro_usdt=100_000_000,
        index_price_micro_usdt=100_000_000,
        age_seconds=Decimal("1"))


def book(symbol):
    return matcher.OrderBook(
        symbol,
        bids=(matcher.BookLevel(9_900, 1_000),),
        asks=(matcher.BookLevel(10_000, 1_000),))


def proposal(strategy_id, tier, candidate_id, margin=10_000_000):
    symbol = "C-BTC-100000-261120"
    parent_id = candidate_id
    order = matcher.ParentOrder(
        parent_trade_id=parent_id, strategy_id=strategy_id,
        regime_id="REG-01", settlement_currency="USDT",
        legs=(matcher.OrderLeg(
            instrument_symbol=symbol, underlying="BTC", option_type="CALL",
            side="BUY", quantity=1, contract_multiplier_e8=100_000,
            strike_price_micro_usdt=100_000, lot_size=1,
            book=book(symbol), ltp_micro_usdt=1_000_000,
            underlying_mark_micro_usdt=100_000_000),))
    snapshot = sentinel.CandidateSnapshot(
        candidate_id=parent_id, strategy_id=strategy_id, underlying="BTC",
        margin_required_atomic=margin, delta_candidate=Decimal("0.5"),
        vega_candidate_micro_usdt=1_000_000, r_contract_atomic=10_000_000)
    return pipeline.CandidateProposal(
        strategy_id=strategy_id, regime_id="REG-01", tier=tier,
        priority_score=0, snapshot=snapshot, parent_order=order)


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self._raw = tempfile.TemporaryDirectory()
        self.conn = db.initialise(pathlib.Path(self._raw.name) / "sandwich.db")
        self.pipe = pipeline.ForwardExecutionPipeline(
            self.conn, sentinel.SentinelConfig(),
            matcher.MatcherConfig(illiquidity_step_bps_e8=0),
            proposal_provider=lambda *args: list(self.proposals))

    def tearDown(self):
        self.conn.close()
        self._raw.cleanup()

    def run_cycle(self, current=None):
        return self.pipe.run_cycle(
            current or now(), regime(), {}, oracle(), portfolio())

    def seed_orders(self, count, created_at, prefix="seed"):
        for index in range(count):
            self.conn.execute(
                "INSERT INTO orders (order_id, trade_id, instrument_symbol,"
                " underlying, side, quantity, status, cost_model_version,"
                " created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                ("{0}-o{1}".format(prefix, index),
                 "{0}-t{1}".format(prefix, index),
                 "C-BTC-100000-261120", "BTC", "BUY", 1, "FILLED",
                 "test", created_at))

    def test_fifty_trade_ceiling_executes_and_blocks_next(self):
        self.seed_orders(49, now().strftime("%Y-%m-%dT%H:%M:%S.000Z"))
        self.proposals = [proposal("STRAT-01", 1, "c50")]
        first = self.run_cycle()
        self.assertEqual(first.trades_executed, 1)
        self.assertEqual(first.daily_trade_count, 50)
        self.assertTrue(first.ceiling_reached)
        self.proposals = [proposal("STRAT-01", 1, "c51")]
        second = self.run_cycle()
        self.assertEqual(second.trades_executed, 0)
        self.assertTrue(second.ceiling_reached)
        self.assertEqual(second.daily_trade_count, 50)

    def test_daily_rollover_resets_count(self):
        yesterday = (now() - dt.timedelta(days=1)).strftime(
            "%Y-%m-%dT%H:%M:%S.000Z")
        self.seed_orders(50, yesterday, prefix="old")
        self.proposals = [proposal("STRAT-01", 1, "today")]
        result = self.run_cycle()
        self.assertEqual(result.daily_trade_count, 1)
        self.assertEqual(result.trades_executed, 1)

    def test_tier_one_preferred_then_two_then_three(self):
        self.proposals = [
            proposal("STRAT-05", 3, "tier3"),
            proposal("STRAT-03", 2, "tier2"),
            proposal("STRAT-01", 1, "tier1"),
        ]
        result = self.run_cycle()
        self.assertEqual(result.dispatched_candidates,
                         ["tier1", "tier2", "tier3"])
        self.assertEqual(result.trades_executed, 3)

    def test_sentinel_veto_does_not_stop_other_candidates(self):
        self.proposals = [
            proposal("STRAT-01", 1, "vetoed", margin=90_000_000),
            proposal("STRAT-03", 1, "allowed"),
        ]
        result = self.run_cycle()
        self.assertEqual(result.trades_executed, 1)
        self.assertEqual(result.dispatched_candidates, ["allowed"])
        self.assertEqual(len(result.vetoed_candidates), 1)
        self.assertEqual(result.vetoed_candidates[0]["gate_id"], "GATE-3")

    def test_insufficient_regime_yields_no_candidates(self):
        empty = regimes.RegimeEvaluation(
            regime_id=None, regime_name="INSUFFICIENT_DATA", gate_matched="G0",
            bar_count=100, adx=None, plus_di=None, minus_di=None, ema_20=None,
            ema_slope=None, atr_14=None, atr_percentile=None,
            bbw_percentile=None, in_squeeze=False)
        result = self.pipe.run_cycle(now(), empty, {}, oracle(), portfolio())
        self.assertEqual(result.trades_executed, 0)
        self.assertEqual(result.trades_evaluated, 0)
        self.assertIsNone(result.regime_id)

    def test_tier_three_is_eligible_when_alone(self):
        self.proposals = [proposal("STRAT-05", 3, "recovery")]
        result = self.run_cycle()
        self.assertEqual(result.dispatched_candidates, ["recovery"])
        self.assertEqual(result.trades_executed, 1)


class TierAndResolverTests(unittest.TestCase):
    def setUp(self):
        self._raw = tempfile.TemporaryDirectory()
        self.conn = db.initialise(pathlib.Path(self._raw.name) / "sandwich.db")

    def tearDown(self):
        self.conn.close()
        self._raw.cleanup()

    def test_bucket_tiers_use_score_and_lcb(self):
        for index in range(10):
            scorecard.record_trade(
                self.conn, "w{0}".format(index), "STRAT-01", "REG-01",
                500_000, 1_000_000)
        for index in range(10):
            scorecard.record_trade(
                self.conn, "l{0}".format(index), "STRAT-03", "REG-01",
                -500_000, 1_000_000)
        self.assertEqual(pipeline.bucket_priority(
            self.conn, "STRAT-01", "REG-01")[0], 1)
        self.assertEqual(pipeline.bucket_priority(
            self.conn, "STRAT-05", "REG-01")[0], 2)
        self.assertEqual(pipeline.bucket_priority(
            self.conn, "STRAT-03", "REG-01")[0], 3)

    def seed_instrument(self, symbol, strike):
        self.conn.execute(
            "INSERT INTO instruments (instrument_symbol, underlying,"
            " instrument_type, settlement_currency, tick_size_micro_usdt,"
            " strike_price_micro_usdt, lot_size, contract_multiplier,"
            " expiry_at, is_active) VALUES (?,?,?,?,?,?,?,?,?,1)",
            (symbol, "BTC", "CALL", "USDT", 100_000, strike, 1,
             100_000, "2026-12-31T08:00:00.000Z"))

    def test_structural_resolver_builds_a_proposal(self):
        symbol = "C-BTC-100000-261231"
        self.seed_instrument(symbol, 100_000_000)
        self.seed_instrument("C-BTC-101000-261231", 101_000_000)
        books = {symbol: book(symbol)}
        ticker = Ticker(
            symbol, 1_000_000, 100_000_000, 9_900, 10_000,
            "2026-11-19T12:00:00.000Z", delta=Decimal("0.5"),
            vega_micro_usdt=1_000_000, iv=Decimal("0.5"))
        resolver = pipeline.ForwardProposalResolver(
            self.conn, tickers={symbol: ticker})
        resolver.current_time_utc = now()
        proposals = resolver.resolve_candidate_proposals(
            regime(), books, oracle(), ["STRAT-01"])
        self.assertEqual(len(proposals), 1)
        self.assertEqual(proposals[0].strategy_id, "STRAT-01")
        self.assertEqual(proposals[0].parent_order.legs[0].book.instrument_symbol,
                         symbol)

    def test_structural_resolver_skips_missing_ticker(self):
        symbol = "C-BTC-100000-261231"
        self.seed_instrument(symbol, 100_000_000)
        self.seed_instrument("C-BTC-101000-261231", 101_000_000)
        resolver = pipeline.ForwardProposalResolver(self.conn)
        resolver.current_time_utc = now()
        self.assertEqual(resolver.resolve_candidate_proposals(
            regime(), {symbol: book(symbol)}, oracle(), ["STRAT-01"]), [])


if __name__ == "__main__":
    unittest.main()
