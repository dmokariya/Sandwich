"""Unit tests for the 50-trade ceiling and tiered candidate dispatch."""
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
from app.engine import bootstrap, matcher, pipeline, scorecard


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
        bids=(matcher.BookLevel(990_000, 1_000),),
        asks=(matcher.BookLevel(1_000_000, 1_000),))


def proposal(strategy_id, candidate_id, margin=10_000_000):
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
            underlying_mark_micro_usdt=100_000_000),),
        margin_required_micro_usdt=margin,
        r_contract_micro_usdt=margin, r_plan_micro_usdt=margin)
    snapshot = sentinel.CandidateSnapshot(
        candidate_id=parent_id, strategy_id=strategy_id, underlying="BTC",
        margin_required_atomic=margin, delta_candidate=Decimal("0.5"),
        vega_candidate_micro_usdt=1_000_000, r_contract_atomic=margin)
    return pipeline.CandidateProposal(
        strategy_id=strategy_id, regime_id="REG-01",
        snapshot=snapshot, parent_order=order)


def resolve(resolver, regime_obj, books, ids):
    """Resolve structurally with a permissive trigger test double."""
    permissive = triggers.TriggerSpec(("test",), (lambda view: True,))
    views = {"BTC": object(), "ETH": object()}
    with mock.patch.object(pipeline.triggers, "trigger_for",
                           return_value=permissive):
        return resolver.resolve_candidate_proposals(
            regime_obj, books, oracle(), ids, market_views=views)


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self._raw = tempfile.TemporaryDirectory()
        self.conn = db.initialise(pathlib.Path(self._raw.name) / "sandwich.db")
        bootstrap.ensure_account(self.conn)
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
        self.proposals = [proposal("STRAT-01", "c50")]
        first = self.run_cycle()
        self.assertEqual(first.trades_executed, 1)
        self.assertEqual(first.daily_trade_count, 50)
        self.assertTrue(first.ceiling_reached)
        self.proposals = [proposal("STRAT-01", "c51")]
        second = self.run_cycle()
        self.assertEqual(second.trades_executed, 0)
        self.assertTrue(second.ceiling_reached)
        self.assertEqual(second.daily_trade_count, 50)

    def test_daily_rollover_resets_count(self):
        yesterday = (now() - dt.timedelta(days=1)).strftime(
            "%Y-%m-%dT%H:%M:%S.000Z")
        self.seed_orders(50, yesterday, prefix="old")
        self.proposals = [proposal("STRAT-01", "today")]
        result = self.run_cycle()
        self.assertEqual(result.daily_trade_count, 1)
        self.assertEqual(result.trades_executed, 1)

    def test_dispatch_order_is_deterministic_not_statistical(self):
        self.proposals = [
            proposal("STRAT-05", "s05"),
            proposal("STRAT-03", "s03"),
            proposal("STRAT-01", "s01"),
        ]
        result = self.run_cycle()
        self.assertEqual(result.dispatched_candidates,
                         ["s01", "s03", "s05"])
        self.assertEqual(result.trades_executed, 3)

    def test_sentinel_veto_does_not_stop_other_candidates(self):
        self.proposals = [
            proposal("STRAT-01", "vetoed", margin=90_000_000),
            proposal("STRAT-03", "allowed"),
        ]
        result = self.run_cycle()
        self.assertEqual(result.trades_executed, 1)
        self.assertEqual(result.dispatched_candidates, ["allowed"])
        self.assertEqual(len(result.vetoed_candidates), 1)
        self.assertEqual(result.vetoed_candidates[0]["gate_id"], "GATE-3")
        self.assertEqual(result.vetoed_candidates[0]["strategy_id"], "STRAT-01")
        self.assertEqual(len(result.triggered_candidates), 2)
        self.assertEqual(
            [item["strategy_id"] for item in result.triggered_candidates],
            ["STRAT-01", "STRAT-03"])
        self.assertEqual(len(result.executed_trades), 1)
        self.assertEqual(result.executed_trades[0]["strategy_id"], "STRAT-03")
        self.assertEqual(
            result.executed_trades[0]["instrument_symbol"],
            "C-BTC-100000-261120")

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

    def test_negative_bucket_is_never_removed_from_eligibility(self):
        for index in range(10):
            scorecard.record_trade(
                self.conn, "loss-{0}".format(index), "STRAT-05", "REG-01",
                -500_000, 1_000_000)
        self.assertEqual(
            pipeline.eligible_strategy_ids("REG-01"),
            [spec.strategy_id for spec in strategies.STRATEGIES
             if "REG-01" in spec.eligible_regimes])
        self.proposals = [proposal("STRAT-05", "recovery")]
        result = self.run_cycle()
        self.assertEqual(result.dispatched_candidates, ["recovery"])
        self.assertEqual(result.trades_executed, 1)


class StructuralAndResolverTests(unittest.TestCase):
    def setUp(self):
        self._raw = tempfile.TemporaryDirectory()
        self.conn = db.initialise(pathlib.Path(self._raw.name) / "sandwich.db")

    def tearDown(self):
        self.conn.close()
        self._raw.cleanup()

    def test_eligibility_ignores_score_lcb_and_win_rate(self):
        for index in range(10):
            scorecard.record_trade(
                self.conn, "w{0}".format(index), "STRAT-01", "REG-01",
                500_000, 1_000_000)
        for index in range(10):
            scorecard.record_trade(
                self.conn, "l{0}".format(index), "STRAT-03", "REG-01",
                -500_000, 1_000_000)
        baseline = pipeline.eligible_strategy_ids("REG-01")
        self.assertEqual(
            baseline,
            [spec.strategy_id for spec in strategies.STRATEGIES
             if "REG-01" in spec.eligible_regimes])
        self.assertIn("STRAT-03", baseline)
        self.assertIn("STRAT-01", baseline)

    def test_structural_ratios_are_preserved_in_execution_legs(self):
        names = ["C-BTC-{0}-261231".format(k) for k in
                 (100000, 101000, 102000, 103000)]
        for index, name in enumerate(names):
            self.seed_instrument(name, (100 + index * 1) * 1_000_000)
        tickers = {name: Ticker(
            name, 1_000_000, 100_000_000, 990_000, 1_000_000,
            "2026-11-19T12:00:00.000Z", delta=Decimal("0.5"),
            vega_micro_usdt=1_000_000, iv=Decimal("0.5"),
            turnover_24h_micro_usdt=2_000_000_000_000,
            open_interest_micro_usdt=300_000_000_000,
            bid_size_contracts=1_000, ask_size_contracts=1_000) for name in names}
        books = {name: book(name) for name in names}
        resolver = pipeline.ForwardProposalResolver(
            self.conn, tickers=tickers)
        resolver.current_time_utc = now()
        proposals = resolve(
            resolver, regime("REG-03"), books, ["STRAT-11"])
        self.assertEqual(len(proposals), 1)
        quantities = [leg.quantity for leg in proposals[0].parent_order.legs]
        self.assertEqual(quantities, [1, 2, 1])

    def test_atm_strike_width_ignores_narrower_wing_gaps(self):
        strikes = [90_000_000, 90_500_000, 100_000_000, 101_000_000,
                   102_000_000, 103_000_000, 104_000_000]
        width = pipeline.atm_strike_width(strikes, strikes.index(100_000_000))
        self.assertEqual(width, 1_000_000)

    def test_offset_leg_resolves_on_non_uniform_strike_ladder(self):
        # A 500-USDT gap in the far wing used to collapse W to 500, pushing
        # every offset leg onto strikes that are not listed. The money ladder
        # is 1,000 USDT wide, so STRAT-12 must resolve at ATM+1W.
        strikes = {
            "C-BTC-90000-261231": 90_000_000,
            "C-BTC-90500-261231": 90_500_000,
            "C-BTC-100000-261231": 100_000_000,
            "C-BTC-101000-261231": 101_000_000,
            "C-BTC-102000-261231": 102_000_000,
            "C-BTC-103000-261231": 103_000_000,
            "C-BTC-104000-261231": 104_000_000,
        }
        for symbol, strike in strikes.items():
            self.seed_instrument(symbol, strike)
        tickers = {name: Ticker(
            name, 1_000_000, 100_000_000, 990_000, 1_000_000,
            "2026-11-19T12:00:00.000Z", delta=Decimal("0.5"),
            vega_micro_usdt=1_000_000, iv=Decimal("0.5"),
            turnover_24h_micro_usdt=2_000_000_000_000,
            open_interest_micro_usdt=300_000_000_000,
            bid_size_contracts=1_000, ask_size_contracts=1_000)
            for name in strikes}
        books = {name: book(name) for name in strikes}
        resolver = pipeline.ForwardProposalResolver(
            self.conn, tickers=tickers)
        resolver.current_time_utc = now()
        proposals = resolve(resolver, regime(), books, ["STRAT-12"])
        self.assertEqual(len(proposals), 1)
        leg = proposals[0].parent_order.legs[0]
        self.assertEqual(leg.strike_price_micro_usdt, 101_000_000)

    def seed_instrument(self, symbol, strike, underlying="BTC"):
        self.conn.execute(
            "INSERT OR REPLACE INTO instruments (instrument_symbol, underlying,"
            " instrument_type, settlement_currency, tick_size_micro_usdt,"
            " strike_price_micro_usdt, lot_size, contract_multiplier,"
            " expiry_at, is_active) VALUES (?,?,?,?,?,?,?,?,?,1)",
            (symbol, underlying, "CALL", "USDT", 100_000, strike, 1,
             100_000, "2026-12-31T08:00:00.000Z"))

    def test_resolver_uses_ticker_quote_when_l2_book_missing(self):
        symbol = "C-BTC-100000-261231"
        self.seed_instrument(symbol, 100_000_000)
        self.seed_instrument("C-BTC-101000-261231", 101_000_000)
        ticker = Ticker(
            symbol, 1_000_000, 100_000_000, 990_000, 1_000_000,
            "2026-11-19T12:00:00.000Z", delta=Decimal("0.5"),
            vega_micro_usdt=1_000_000, iv=Decimal("0.5"),
            turnover_24h_micro_usdt=2_000_000_000_000,
            open_interest_micro_usdt=300_000_000_000,
            bid_size_contracts=1_000, ask_size_contracts=1_000)
        resolver = pipeline.ForwardProposalResolver(
            self.conn, tickers={symbol: ticker})
        resolver.current_time_utc = now()
        proposals = resolve(resolver, regime(), {}, ["STRAT-01"])
        self.assertEqual(len(proposals), 1)
        book = proposals[0].parent_order.legs[0].book
        self.assertEqual(book.bids[0].price_micro_usdt, 990_000)
        self.assertEqual(book.asks[0].price_micro_usdt, 1_000_000)

    def test_each_underlying_uses_its_own_market_view(self):
        from types import SimpleNamespace
        btc = "C-BTC-100000-261231"
        eth = "C-ETH-100000-261231"
        self.seed_instrument(btc, 100_000_000, "BTC")
        self.seed_instrument("C-BTC-101000-261231", 101_000_000, "BTC")
        self.seed_instrument(eth, 100_000_000, "ETH")
        self.seed_instrument("C-ETH-101000-261231", 101_000_000, "ETH")
        tickers = {name: Ticker(
            name, 1_000_000, 100_000_000, 990_000, 1_000_000,
            "2026-11-19T12:00:00.000Z", delta=Decimal("0.5"),
            vega_micro_usdt=1_000_000, iv=Decimal("0.5"),
            turnover_24h_micro_usdt=2_000_000_000_000,
            open_interest_micro_usdt=300_000_000_000,
            bid_size_contracts=1_000, ask_size_contracts=1_000)
            for name in (btc, "C-BTC-101000-261231", eth,
                         "C-ETH-101000-261231")}
        books = {name: book(name) for name in tickers}
        resolver = pipeline.ForwardProposalResolver(
            self.conn, tickers=tickers)
        resolver.current_time_utc = now()
        eth_only = triggers.TriggerSpec(
            ("eth",), (lambda view: getattr(view, "tag", None) == "ETH",))
        with mock.patch.object(pipeline.triggers, "trigger_for",
                               return_value=eth_only):
            proposals = resolver.resolve_candidate_proposals(
                regime(), books, oracle(), ["STRAT-01"],
                market_views={"BTC": SimpleNamespace(tag="BTC"),
                              "ETH": SimpleNamespace(tag="ETH")})
        self.assertEqual(len(proposals), 1)
        self.assertEqual(proposals[0].snapshot.underlying, "ETH")

    def test_structural_resolver_builds_a_proposal(self):
        symbol = "C-BTC-100000-261231"
        self.seed_instrument(symbol, 100_000_000)
        self.seed_instrument("C-BTC-101000-261231", 101_000_000)
        books = {symbol: book(symbol)}
        ticker = Ticker(
            symbol, 1_000_000, 100_000_000, 990_000, 1_000_000,
            "2026-11-19T12:00:00.000Z", delta=Decimal("0.5"),
            vega_micro_usdt=1_000_000, iv=Decimal("0.5"),
            turnover_24h_micro_usdt=2_000_000_000_000,
            open_interest_micro_usdt=300_000_000_000,
            bid_size_contracts=1_000, ask_size_contracts=1_000)
        resolver = pipeline.ForwardProposalResolver(
            self.conn, tickers={symbol: ticker})
        resolver.current_time_utc = now()
        proposals = resolve(
            resolver, regime(), books, ["STRAT-01"])
        self.assertEqual(len(proposals), 1)
        self.assertEqual(proposals[0].strategy_id, "STRAT-01")
        self.assertEqual(proposals[0].parent_order.legs[0].book.instrument_symbol,
                         symbol)

    def test_cost_gate_rejects_a_target_below_round_trip_cost(self):
        symbol = "C-BTC-100000-261231"
        self.seed_instrument(symbol, 100_000_000)
        self.seed_instrument("C-BTC-101000-261231", 101_000_000)
        ticker = Ticker(
            symbol, 1_000_000, 100_000_000, 990_000, 1_000_000,
            "2026-11-19T12:00:00.000Z", delta=Decimal("0.5"),
            vega_micro_usdt=1_000_000, iv=Decimal("0.5"),
            turnover_24h_micro_usdt=2_000_000_000_000,
            open_interest_micro_usdt=300_000_000_000,
            bid_size_contracts=1_000, ask_size_contracts=1_000)
        resolver = pipeline.ForwardProposalResolver(
            self.conn, tickers={symbol: ticker})
        resolver.current_time_utc = now()
        with mock.patch.object(
                pipeline.matcher, "estimate_round_trip_friction",
                return_value=10**12):
            proposals = resolve(
                resolver, regime(), {symbol: book(symbol)}, ["STRAT-01"])
        self.assertEqual(proposals, [])
        self.assertIn(
            "EDGE_BELOW_COSTS",
            [item["reason"] for item in resolver.drain_rejections()])

    def test_stablecoin_underlyings_are_not_dispatched(self):
        for symbol, underlying in (("BINANCE_SPOT:USDCUSDT", "USDC"),
                                   ("BINANCE_SPOT:BTCUSDT", "BTC")):
            self.conn.execute(
                "INSERT INTO instruments (instrument_symbol, exchange,"
                " underlying, instrument_type, settlement_currency,"
                " quote_currency, base_currency, tick_size_micro_usdt,"
                " lot_size, contract_multiplier, is_active)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,1)",
                (symbol, "BINANCE_SPOT", underlying, "SPOT", "USDT",
                 "USDT", underlying, 1, 1, 1))
        resolver = pipeline.ForwardProposalResolver(self.conn)
        grouped = resolver._instruments(now())
        self.assertNotIn(("BINANCE_SPOT", "USDC"), grouped)
        self.assertIn(("BINANCE_SPOT", "BTC"), grouped)

    def test_structural_resolver_skips_missing_ticker(self):
        symbol = "C-BTC-100000-261231"
        self.seed_instrument(symbol, 100_000_000)
        self.seed_instrument("C-BTC-101000-261231", 101_000_000)
        resolver = pipeline.ForwardProposalResolver(self.conn)
        resolver.current_time_utc = now()
        self.assertEqual(resolve(
            resolver, regime(), {symbol: book(symbol)}, ["STRAT-01"]), [])

    def test_resolver_fails_closed_without_market_view(self):
        symbol = "C-BTC-100000-261231"
        self.seed_instrument(symbol, 100_000_000)
        self.seed_instrument("C-BTC-101000-261231", 101_000_000)
        resolver = pipeline.ForwardProposalResolver(self.conn)
        resolver.current_time_utc = now()
        self.assertEqual(resolver.resolve_candidate_proposals(
            regime(), {symbol: book(symbol)}, oracle(), ["STRAT-01"]), [])


if __name__ == "__main__":
    unittest.main()
