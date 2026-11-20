"""Acceptance tests for per-underlying dispatch, unique signals and capacity."""
from __future__ import annotations

import datetime as dt
import pathlib
import tempfile
import unittest
from decimal import Decimal
from types import SimpleNamespace
from unittest import mock

from app import db
from app.adapters.delta_client import Ticker
from app.domain import intelligence, regimes, sentinel, strategies, triggers
from app.engine import bootstrap, funnel, matcher, pipeline

UTC = dt.timezone.utc
MICRO = 1_000_000
SYMBOL = "C-BTC-100000-261231"
EXPIRY = "2026-12-31T08:00:00.000Z"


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


def book(symbol=SYMBOL):
    return matcher.OrderBook(
        symbol, bids=(matcher.BookLevel(990_000, 1_000),),
        asks=(matcher.BookLevel(1_000_000, 1_000),))


def ticker(symbol=SYMBOL, mark=1_000_000, index=100_000_000):
    return Ticker(
        symbol=symbol, mark_price_micro_usdt=mark,
        index_price_micro_usdt=index, best_bid_micro_usdt=990_000,
        best_ask_micro_usdt=1_000_000, timestamp=now().strftime(
            "%Y-%m-%dT%H:%M:%S.000Z"),
        delta=Decimal("0.5"), vega_micro_usdt=1_000_000, iv=Decimal("0.5"),
        turnover_24h_micro_usdt=2_000_000_000_000,
        open_interest_micro_usdt=300_000_000_000,
        bid_size_contracts=1_000, ask_size_contracts=1_000)


def proposal(index: int, margin=1_000_000, strategy="STRAT-01",
             signal_key=None):
    trade_id = "trade-{0}".format(index)
    order = matcher.ParentOrder(
        parent_trade_id=trade_id, strategy_id=strategy,
        regime_id="REG-01", settlement_currency="USDT",
        legs=(matcher.OrderLeg(
            instrument_symbol=SYMBOL, underlying="BTC", option_type="CALL",
            side="BUY", quantity=1, contract_multiplier_e8=100_000,
            strike_price_micro_usdt=100_000_000, lot_size=1,
            book=book(), ltp_micro_usdt=1_000_000,
            underlying_mark_micro_usdt=100_000_000, expiry_at=EXPIRY),),
        margin_required_micro_usdt=margin,
        r_contract_micro_usdt=margin, r_plan_micro_usdt=margin,
        signal_key=signal_key or "sig-{0}".format(index),
        signal_metadata={"underlying": "BTC",
                         "candle_open_at": "2026-11-20T12:00:00.000Z",
                         "direction": "CALL"})
    snapshot = sentinel.CandidateSnapshot(
        candidate_id=trade_id, strategy_id=strategy, underlying="BTC",
        margin_required_atomic=margin, delta_candidate=Decimal("0.5"),
        vega_candidate_micro_usdt=1_000_000, r_contract_atomic=margin,
        instrument_class="OPTION", underlying_notional_atomic=100_000_000,
        signal_key=signal_key or "sig-{0}".format(index))
    return pipeline.CandidateProposal(
        strategy_id=strategy, regime_id="REG-01", snapshot=snapshot,
        parent_order=order, signal_key=signal_key or "sig-{0}".format(index))


class CapacityTests(unittest.TestCase):
    def setUp(self):
        self._raw = tempfile.TemporaryDirectory()
        self.conn = db.initialise(pathlib.Path(self._raw.name) / "sandwich.db")
        bootstrap.ensure_account(self.conn)
        self.conn.execute(
            "INSERT INTO instruments (instrument_symbol, underlying,"
            " instrument_type, settlement_currency, quote_currency,"
            " tick_size_micro_usdt, strike_price_micro_usdt, lot_size,"
            " contract_multiplier, expiry_at, is_active)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,1)",
            (SYMBOL, "BTC", "CALL", "USDT", "USDT", 100_000,
             100_000_000, 1, 100_000, EXPIRY))
        self.proposals = []
        self.pipe = pipeline.ForwardExecutionPipeline(
            self.conn, sentinel.SentinelConfig(),
            matcher.MatcherConfig(illiquidity_step_bps_e8=0),
            proposal_provider=lambda *args: list(self.proposals),
            portfolio_provider=self.portfolio)

    def tearDown(self):
        self.conn.close()
        self._raw.cleanup()

    def open_count(self):
        return int(self.conn.execute(
            "SELECT COUNT(DISTINCT trade_id) FROM positions"
            " WHERE status <> 'CLOSED'").fetchone()[0])

    def portfolio(self):
        count = self.open_count()
        rows = self.conn.execute(
            "SELECT DISTINCT trade_id FROM positions"
            " WHERE status <> 'CLOSED'").fetchall()
        return sentinel.PortfolioState(
            equity_start_of_day_atomic=10_000 * MICRO,
            current_equity_atomic=10_000 * MICRO,
            peak_equity_atomic=10_000 * MICRO,
            realized_pnl_atomic=0, unrealized_pnl_atomic=0,
            margin_committed_atomic=0,
            wallet_balance_atomic=10_000 * MICRO,
            open_positions_count=count,
            open_positions_by_strategy={"STRAT-01": count},
            open_positions_by_underlying={"BTC": count},
            available_cash_atomic=10_000 * MICRO)

    def close_all(self):
        self.conn.execute(
            "UPDATE positions SET status='CLOSED', closed_at=?"
            " WHERE status <> 'CLOSED'",
            (now().strftime("%Y-%m-%dT%H:%M:%S.000Z"),))

    def run_one(self, item):
        self.proposals = [item]
        return self.pipe.run_cycle(
            now(), regime(), {}, sentinel.OracleState(
                100_100_000, 100_000_000, Decimal("1")),
            self.portfolio())

    def test_capacity_is_recycled_and_fifty_sequential_entries_execute(self):
        executed = 0
        index = 0
        while executed < 50:
            index += 1
            result = self.run_one(proposal(index))
            if result.trades_executed:
                executed += 1
            else:
                # Capacity is full: recycle it the way a real exit would.
                self.assertTrue(any(
                    veto.get("gate_id") == "GATE-5"
                    for veto in result.vetoed_candidates))
                self.close_all()
        self.assertEqual(executed, 50)
        self.assertEqual(pipeline.daily_trade_count(self.conn, now()), 50)
        result = self.run_one(proposal(index + 1))
        self.assertTrue(result.ceiling_reached)
        self.assertEqual(result.trades_executed, 0)

    def test_after_every_fill_the_next_candidate_sees_it(self):
        config = sentinel.SentinelConfig(max_positions=1, max_positions_per_strategy=1)
        self.pipe.sentinel_config = config
        self.proposals = [proposal(1), proposal(2)]
        result = self.pipe.run_cycle(
            now(), regime(), {}, sentinel.OracleState(
                100_100_000, 100_000_000, Decimal("1")),
            self.portfolio())
        self.assertEqual(result.trades_executed, 1)
        sessions = [veto for veto in result.vetoed_candidates
                    if veto.get("gate_id") == "GATE-5"]
        self.assertEqual(len(sessions), 1)
        self.assertEqual(self.open_count(), 1)

    def test_candidates_are_ranked_across_instruments(self):
        import dataclasses
        low = dataclasses.replace(proposal(1), rank_score=10)
        high = dataclasses.replace(proposal(2), rank_score=900)
        self.proposals = [low, high]
        result = self.pipe.run_cycle(
            now(), regime(), {}, sentinel.OracleState(
                100_100_000, 100_000_000, Decimal("1")), self.portfolio())
        self.assertEqual(result.dispatched_candidates,
                         ["trade-2", "trade-1"])

    def test_duplicate_signal_cannot_create_a_second_entry(self):
        first = proposal(1, signal_key="same-event")
        self.assertEqual(self.run_one(first).trades_executed, 1)
        self.close_all()
        duplicate = proposal(2, signal_key="same-event")
        result = self.run_one(duplicate)
        self.assertEqual(result.trades_executed, 0)
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM signal_events WHERE signal_key='same-event'"
        ).fetchone()[0], 1)

    def test_repeated_legitimate_signal_gets_a_new_trade_id(self):
        first = proposal(1, signal_key="bar-1:CALL")
        second = proposal(2, signal_key="bar-2:CALL")
        self.assertEqual(self.run_one(first).trades_executed, 1)
        self.assertEqual(self.run_one(second).trades_executed, 1)
        ids = [row[0] for row in self.conn.execute(
            "SELECT trade_id FROM orders ORDER BY trade_id")]
        self.assertEqual(len(set(ids)), 2)
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM signal_events").fetchone()[0], 2)

    def test_excess_portfolio_exposure_is_vetoed(self):
        self.pipe.sentinel_config = sentinel.SentinelConfig(
            max_directional_concentration_pct=Decimal("0.001"))
        result = self.run_one(proposal(1, margin=100_000))
        self.assertEqual(result.trades_executed, 0)
        self.assertTrue(any(
            veto.get("gate_id") == "GATE-9"
            for veto in result.vetoed_candidates))


class IstDayTests(unittest.TestCase):
    def setUp(self):
        self._raw = tempfile.TemporaryDirectory()
        self.conn = db.initialise(pathlib.Path(self._raw.name) / "sandwich.db")

    def tearDown(self):
        self.conn.close()
        self._raw.cleanup()

    def seed(self, stamp):
        self.conn.execute(
            "INSERT INTO orders (order_id, trade_id, instrument_symbol,"
            " underlying, side, quantity, status, cost_model_version,"
            " created_at) VALUES (?,?,?,?,?,?,?,?,?)",
            ("o-" + stamp, "t-" + stamp, SYMBOL, "BTC", "BUY", 1,
             "FILLED", "test", stamp))

    def test_counter_resets_at_midnight_ist(self):
        # 23:59 IST on 2026-11-20 is 18:29 UTC; 00:01 IST is 18:31 UTC.
        self.seed("2026-11-20T18:29:00.000Z")
        late = dt.datetime(2026, 11, 20, 18, 29, tzinfo=UTC)
        self.assertEqual(pipeline.daily_trade_count(self.conn, late), 1)
        early = dt.datetime(2026, 11, 20, 18, 31, tzinfo=UTC)
        self.assertEqual(funnel.ist_day(late), "2026-11-20")
        self.assertEqual(funnel.ist_day(early), "2026-11-21")
        self.assertEqual(pipeline.daily_trade_count(self.conn, early), 0)


class UnderlyingIndependenceTests(unittest.TestCase):
    def setUp(self):
        self._raw = tempfile.TemporaryDirectory()
        self.conn = db.initialise(pathlib.Path(self._raw.name) / "sandwich.db")

    def tearDown(self):
        self.conn.close()
        self._raw.cleanup()

    def seed(self, symbol, underlying, strike, instrument_type="CALL"):
        self.conn.execute(
            "INSERT OR REPLACE INTO instruments (instrument_symbol, underlying,"
            " instrument_type, settlement_currency, quote_currency,"
            " tick_size_micro_usdt, strike_price_micro_usdt, lot_size,"
            " contract_multiplier, expiry_at, is_active)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,1)",
            (symbol, underlying, instrument_type, "USDT", "USDT", 100_000,
             None if instrument_type in ("PERP", "SPOT") else strike, 1,
             100_000, EXPIRY if instrument_type != "PERP" else None))

    def test_each_underlying_uses_its_own_view_and_regime(self):
        self.seed("C-BTC-100000-261231", "BTC", 100_000_000)
        self.seed("C-BTC-101000-261231", "BTC", 101_000_000)
        self.seed("C-ETH-3000-261231", "ETH", 3_000_000_000)
        self.seed("C-ETH-3010-261231", "ETH", 3_010_000_000)
        tickers = {
            name: ticker(name, 1_000_000,
                         100_000_000 if "BTC" in name else 3_000_000_000)
            for name in ("C-BTC-100000-261231", "C-BTC-101000-261231",
                         "C-ETH-3000-261231", "C-ETH-3010-261231")}
        books = {name: book(name) for name in tickers}
        resolver = pipeline.ForwardProposalResolver(self.conn, tickers=tickers)
        resolver.current_time_utc = now()
        permissive = triggers.TriggerSpec(
            ("btc",), (lambda view: getattr(view, "tag", None) == "BTC",))
        eth_regime = regime("REG-02")
        with mock.patch.object(pipeline.triggers, "trigger_for",
                               return_value=permissive):
            proposals = resolver.resolve_candidate_proposals(
                regime(), books,
                sentinel.OracleState(100_100_000, 100_000_000, Decimal("1")),
                ["STRAT-01"],
                market_views={"BTC": SimpleNamespace(tag="BTC"),
                              "ETH": SimpleNamespace(tag="ETH")},
                regime_by_underlying={"BTC": regime(), "ETH": eth_regime})
        btc = [p for p in proposals if p.strategy_id == "STRAT-01"]
        self.assertEqual(len(btc), 1)
        self.assertEqual(btc[0].snapshot.underlying, "BTC")
        self.assertTrue(all(
            p.regime_id == "REG-02" for p in proposals
            if p.snapshot.underlying == "ETH"))
        # ETH STRAT-01 is not eligible in REG-02, so it is independently skipped.
        self.assertTrue(all(
            p.regime_id == "REG-01" for p in proposals))

    def test_perpetual_fallback_is_used_when_no_option_chain_exists(self):
        self.seed("SOLUSD", "SOL", 0, "PERP")
        sol_ticker = Ticker(
            symbol="SOLUSD", mark_price_micro_usdt=100_000_000,
            index_price_micro_usdt=100_000_000,
            best_bid_micro_usdt=99_990_000, best_ask_micro_usdt=100_010_000,
            timestamp=now().strftime("%Y-%m-%dT%H:%M:%S.000Z"),
            funding_rate_e8=10_000,
            turnover_24h_micro_usdt=20_000_000_000_000,
            open_interest_micro_usdt=3_000_000_000_000,
            bid_size_contracts=1_000, ask_size_contracts=1_000)
        books = {"SOLUSD": matcher.OrderBook(
            "SOLUSD", bids=(matcher.BookLevel(99_990_000, 1_000),),
            asks=(matcher.BookLevel(100_010_000, 1_000),))}
        resolver = pipeline.ForwardProposalResolver(
            self.conn, tickers={"SOLUSD": sol_ticker})
        resolver.current_time_utc = now()
        permissive = triggers.TriggerSpec(("all",), (lambda view: True,))
        assessment = SimpleNamespace(
            state=intelligence.BULLISH, confidence=70,
            direction="CALL", observations=(), indicators={},
            candle_open_at="2026-11-20T12:00:00.000Z")
        with mock.patch.object(pipeline.triggers, "trigger_for",
                               return_value=permissive):
            proposals = resolver.resolve_candidate_proposals(
                regime(), books,
                sentinel.OracleState(100_100_000, 100_000_000, Decimal("1")),
                ["STRAT-01"],
                market_views={"SOL": SimpleNamespace()},
                assessments={"SOL": assessment},
                regime_by_underlying={"SOL": regime()},
                underlying_filter="SOL")
        direct = [p for p in proposals if p.strategy_id == "STRAT-01"]
        self.assertEqual(len(direct), 1)
        self.assertIsNotNone(direct[0].direct_parent)
        self.assertEqual(direct[0].snapshot.instrument_class, "PERP")
        self.assertGreater(direct[0].direct_parent.r_plan_micro_usdt, 0)
        self.assertIn("maintenance_margin_micro_usdt",
                      direct[0].direct_parent.exit_metadata)
        self.assertIn("liquidation_price_micro_usdt",
                      direct[0].direct_parent.exit_metadata)

    def test_directional_assessment_entry_path_takes_trade(self):
        self.seed("SOLUSD", "SOL", 0, "PERP")
        sol_ticker = Ticker(
            symbol="SOLUSD", mark_price_micro_usdt=100_000_000,
            index_price_micro_usdt=100_000_000,
            best_bid_micro_usdt=99_990_000, best_ask_micro_usdt=100_010_000,
            timestamp=now().strftime("%Y-%m-%dT%H:%M:%S.000Z"),
            funding_rate_e8=10_000,
            turnover_24h_micro_usdt=20_000_000_000_000,
            open_interest_micro_usdt=3_000_000_000_000,
            bid_size_contracts=1_000, ask_size_contracts=1_000)
        books = {"SOLUSD": matcher.OrderBook(
            "SOLUSD", bids=(matcher.BookLevel(99_990_000, 1_000),),
            asks=(matcher.BookLevel(100_010_000, 1_000),))}
        resolver = pipeline.ForwardProposalResolver(
            self.conn, tickers={"SOLUSD": sol_ticker})
        resolver.current_time_utc = now()
        # Non-triggering mock: trigger.triggered() returns False
        untriggered = triggers.TriggerSpec(("fail",), (lambda view: False,))
        assessment = SimpleNamespace(
            state=intelligence.BULLISH, confidence=70,
            direction="CALL", observations=(), indicators={},
            candle_open_at="2026-11-20T12:05:00.000Z",
            compatible_strategies=("STRAT-01", "STRAT-03"))
        with mock.patch.object(pipeline.triggers, "trigger_for",
                               return_value=untriggered):
            proposals = resolver.resolve_candidate_proposals(
                regime(), books,
                sentinel.OracleState(100_100_000, 100_000_000, Decimal("1")),
                ["STRAT-01"],
                market_views={"SOL": SimpleNamespace()},
                assessments={"SOL": assessment},
                regime_by_underlying={"SOL": regime()},
                underlying_filter="SOL")
        direct = [p for p in proposals if p.strategy_id == "STRAT-01"]
        self.assertEqual(len(direct), 1)
        self.assertEqual(direct[0].entry_path, "ASSESSMENT")
        self.assertEqual(direct[0].snapshot.instrument_class, "PERP")


class SignalIdentityTests(unittest.TestCase):
    def test_signal_key_is_stable_and_trade_ids_are_unique_per_bar(self):
        first = pipeline.signal_key_for("STRAT-01", "BTC", "bar-1", "CALL")
        again = pipeline.signal_key_for("STRAT-01", "BTC", "bar-1", "CALL")
        second = pipeline.signal_key_for("STRAT-01", "BTC", "bar-2", "CALL")
        self.assertEqual(first, again)
        self.assertNotEqual(first, second)
        self.assertNotEqual(pipeline.trade_id_for(first),
                            pipeline.trade_id_for(second))
        self.assertEqual(pipeline.trade_id_for(first),
                         pipeline.trade_id_for(again))


if __name__ == "__main__":
    unittest.main()
