"""Cross-cutting constitutional regression tests.

These tests assert the operating philosophy directly: statistics observe, the
Sentinel vetoes, sizing is fixed, the 20/6/120 space is intact and no live
execution path exists.
"""
from __future__ import annotations

import dataclasses
import pathlib
import tempfile
import unittest
from decimal import Decimal
from unittest import mock

from app import db, state
from app.domain import regimes, sentinel, strategies, triggers
from app.engine import matcher, pipeline, scorecard


def candidate(strategy_id="STRAT-01", margin=1_000_000, vega=1_000_000):
    return sentinel.CandidateSnapshot(
        candidate_id="c-1", strategy_id=strategy_id, underlying="BTC",
        margin_required_atomic=margin, delta_candidate=Decimal("0.5"),
        vega_candidate_micro_usdt=vega, r_contract_atomic=margin)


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


def oracle(age="1"):
    return sentinel.OracleState(
        mark_price_micro_usdt=100_000_000,
        index_price_micro_usdt=100_000_000,
        age_seconds=Decimal(age))


class ConstitutionalAlignmentTests(unittest.TestCase):
    def setUp(self):
        self._raw = tempfile.TemporaryDirectory()
        self.path = pathlib.Path(self._raw.name) / "sandwich.db"
        self.conn = db.initialise(self.path)

    def tearDown(self):
        self.conn.close()
        self._raw.cleanup()

    def record(self, trade_id, net=1_000, strategy="STRAT-01", regime="REG-01"):
        return scorecard.record_trade(
            self.conn, trade_id, strategy, regime, net, 1_000_000)

    def test_twenty_strategies_six_regimes_one_hundred_twenty_buckets(self):
        self.assertEqual(len(strategies.STRATEGIES), 20)
        self.assertEqual(len(regimes.REGIME_NAMES), 6)
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM strategy_regime_matrix").fetchone()[0], 120)
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(DISTINCT strategy_id) FROM strategy_regime_matrix"
        ).fetchone()[0], 20)
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(DISTINCT regime_id) FROM strategy_regime_matrix"
        ).fetchone()[0], 6)

    def test_win_rate_and_score_never_eliminate_a_strategy(self):
        for index in range(100):
            self.record("w{0}".format(index), 500_000, "STRAT-01")
        for index in range(100):
            self.record("l{0}".format(index), -500_000, "STRAT-03")
        eligible = pipeline.eligible_strategy_ids("REG-01")
        self.assertIn("STRAT-01", eligible)
        self.assertIn("STRAT-03", eligible)
        self.assertEqual(len(eligible), len([
            spec for spec in strategies.STRATEGIES
            if "REG-01" in spec.eligible_regimes]))

    def _resolver_proposals(self):
        from app.adapters.delta_client import Ticker
        import datetime as dt
        symbol = "C-BTC-100000-261231"
        for name, strike in (("C-BTC-100000-261231", 100_000_000),
                             ("C-BTC-101000-261231", 101_000_000)):
            self.conn.execute(
                "INSERT OR REPLACE INTO instruments (instrument_symbol, underlying,"
                " instrument_type, settlement_currency, tick_size_micro_usdt,"
                " strike_price_micro_usdt, lot_size, contract_multiplier,"
                " expiry_at, is_active) VALUES (?,?,?,?,?,?,?,?,?,1)",
                (name, "BTC", "CALL", "USDT", 100_000, strike, 1, 100_000,
                 "2026-12-31T08:00:00.000Z"))
        ticker = Ticker(
            symbol, 1_000_000, 100_000_000, 990_000, 1_000_000,
            "2026-11-19T12:00:00.000Z", delta=Decimal("0.5"),
            vega_micro_usdt=1_000_000, iv=Decimal("0.5"),
            turnover_24h_micro_usdt=2_000_000_000_000,
            open_interest_micro_usdt=300_000_000_000,
            bid_size_contracts=1_000, ask_size_contracts=1_000)
        books = {symbol: matcher.OrderBook(
            symbol, bids=(matcher.BookLevel(990_000, 1_000),),
            asks=(matcher.BookLevel(1_000_000, 1_000),))}
        regime = regimes.RegimeEvaluation(
            regime_id="REG-01", regime_name="STRONG_BULL_TREND",
            gate_matched="G3", bar_count=200, adx=Decimal(30),
            plus_di=Decimal(20), minus_di=Decimal(5), ema_20=Decimal(100),
            ema_slope=Decimal(1), atr_14=Decimal(10),
            atr_percentile=Decimal(50), bbw_percentile=Decimal(50),
            in_squeeze=False)
        resolver = pipeline.ForwardProposalResolver(
            self.conn, tickers={symbol: ticker})
        resolver.current_time_utc = dt.datetime.now(dt.timezone.utc)
        permissive = triggers.TriggerSpec(("test",), (lambda view: True,))
        with mock.patch.object(pipeline.triggers, "trigger_for",
                               return_value=permissive):
            return resolver.resolve_candidate_proposals(
                regime, books, oracle(), ["STRAT-01"],
                market_views={"BTC": object(), "ETH": object()})

    def test_sizing_stays_one_lot_after_extreme_statistics(self):
        eligible_before = pipeline.eligible_strategy_ids("REG-01")
        before = self._resolver_proposals()
        self.assertEqual(len(before), 1)
        self.assertTrue(all(leg.quantity == 1
                            for leg in before[0].parent_order.legs))
        for index in range(100):
            self.record("w{0}".format(index), 10_000_000, "STRAT-01")
        after = self._resolver_proposals()
        self.assertEqual(len(after), 1)
        self.assertTrue(all(leg.quantity == 1
                            for leg in after[0].parent_order.legs))
        self.assertEqual(pipeline.eligible_strategy_ids("REG-01"),
                         eligible_before)

    def test_negative_lcb_cannot_change_size_or_eligibility(self):
        for index in range(10):
            self.record("loss-{0}".format(index), -10_000_000, "STRAT-01")
        diag = scorecard.diagnostics_for(self.conn, "STRAT-01", "REG-01")
        self.assertEqual(diag.n, 10)
        self.assertIsNotNone(diag.lcb_95)
        self.assertLess(diag.lcb_95, 0)
        proposals = self._resolver_proposals()
        self.assertEqual(len(proposals), 1)
        self.assertTrue(all(leg.quantity == 1
                            for leg in proposals[0].parent_order.legs))
        self.assertIn("STRAT-01",
                      pipeline.eligible_strategy_ids("REG-01"))

    def test_r_multiple_cannot_change_risk_limits(self):
        baseline = dataclasses.asdict(sentinel.SentinelConfig())
        for index in range(50):
            self.record("loss-{0}".format(index), -10_000_000, "STRAT-01")
        self.assertEqual(dataclasses.asdict(sentinel.SentinelConfig()), baseline)
        approved = sentinel.evaluate(
            candidate(), portfolio(), oracle(), sentinel.SentinelConfig())
        self.assertTrue(approved.authorized)
        self.assertIsNone(approved.gate_id)

    def test_statistics_cannot_override_a_sentinel_veto(self):
        for index in range(50):
            self.record("w{0}".format(index), 10_000_000, "STRAT-01")
        breached = portfolio(
            realized_pnl_atomic=-5_000_000,
            current_equity_atomic=95_000_000)
        decision = sentinel.evaluate(
            candidate("STRAT-01"), breached, oracle(), sentinel.SentinelConfig())
        self.assertFalse(decision.authorized)
        self.assertEqual(decision.gate_id, "GATE-1")

    def test_missing_risk_inputs_fail_closed(self):
        for value in (None,):
            decision = sentinel.evaluate(
                candidate(), value, oracle(), sentinel.SentinelConfig())
            self.assertFalse(decision.authorized)
            self.assertEqual(decision.gate_id, "SYS")
        decision = sentinel.evaluate(
            candidate(), portfolio(), None, sentinel.SentinelConfig())
        self.assertFalse(decision.authorized)
        self.assertEqual(decision.gate_id, "SYS")

    def test_scratch_is_the_economic_r_band(self):
        self.assertIs(scorecard.classify_outcome(0, 1_000_000)[0],
                      scorecard.Outcome.SCRATCH)
        self.assertIs(scorecard.classify_outcome(349_999, 1_000_000)[0],
                      scorecard.Outcome.SCRATCH)
        self.assertIs(scorecard.classify_outcome(-100_000, 1_000_000)[0],
                      scorecard.Outcome.SCRATCH)
        result = self.record("scratch", 0)
        self.assertIs(result.outcome, scorecard.Outcome.SCRATCH)
        self.assertEqual(result.experience_score, 0)
        self.assertEqual(result.wins_counter, 0)
        self.assertEqual(result.losses_counter, 0)

    def test_power_state_survives_restart(self):
        state.transition(self.conn, state.Power.POWER_ON)
        self.conn.close()
        self.conn = db.initialise(self.path)
        self.assertIs(state.load(self.conn), state.Power.POWER_ON)

    def test_no_floating_point_monetary_columns(self):
        floating = {"REAL", "FLOAT", "DOUBLE", "NUMERIC"}
        for table, column, declared in db._all_columns(self.conn):
            self.assertNotIn(declared.upper(), floating,
                             "{0}.{1}".format(table, column))
        for table, column, declared in db._financial_columns(self.conn):
            self.assertIn("INT", declared.upper(),
                          "{0}.{1} must be integer atomic".format(table, column))

    def test_no_historical_replay_or_fitting_modules(self):
        tokens = (
            "".join(("back", "test")),
            "".join(("walk", "_forward")),
            "".join(("forward", "_test")),
            "".join(("curve", "_fit")),
            "".join(("hyper", "opt")),
        )
        root = pathlib.Path(__file__).resolve().parents[2] / "app"
        for path in root.rglob("*.py"):
            text = path.read_text(encoding="utf-8").lower()
            for token in tokens:
                self.assertNotIn(token, text, "{0} in {1}".format(token, path))

    def test_open_positions_block_power_off(self):
        self.conn.execute(
            "INSERT INTO positions (reference, trade_id, instrument_symbol,"
            " underlying, instrument_type, settlement_currency,"
            " strike_price_micro_usdt, contract_multiplier, lot_size,"
            " status, quantity, entry_price_micro_usdt, metadata_json)"
            " VALUES ('p','t','C-BTC-1','BTC','CALL','USDT',1,100000,1,"
            " 'OPEN',1,1,'{}')")
        state.transition(self.conn, state.Power.POWER_ON)
        with self.assertRaises(state.TransitionError):
            state.transition(self.conn, state.Power.POWER_OFF)
        self.assertIs(state.load(self.conn), state.Power.POWER_ON)

    def test_no_live_execution_tokens_in_application(self):
        # Fragments avoid tripping the doctrine scanner that this test mirrors.
        forbidden = (
            "".join(("pri", "vate_key")),
            "".join(("api_", "secret")),
            "".join(("place_", "order")),
            "".join(("create_", "order")),
            "".join(("with", "draw")),
            "".join(("de", "posit")),
        )
        root = pathlib.Path(__file__).resolve().parents[2] / "app"
        for path in root.rglob("*.py"):
            text = path.read_text(encoding="utf-8").lower()
            for token in forbidden:
                self.assertNotIn(token, text, "{0} in {1}".format(token, path))

    def test_public_allowlist_has_no_private_routes(self):
        from app.adapters import delta_client
        private = ("".join(("with", "draw")), "".join(("de", "posit")),
                   "wallet", "transfer")
        for path in delta_client.PUBLIC_PATHS:
            self.assertFalse(any(word in path for word in private))
        self.assertTrue(delta_client.PUBLIC_WS_CHANNELS.issubset({
            "v2/ticker", "l2_updates", "candlestick_5m"}))


if __name__ == "__main__":
    unittest.main()
