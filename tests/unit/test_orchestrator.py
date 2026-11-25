"""Unit tests for lifecycle-gated orchestration, candle rings and sweeps."""
from __future__ import annotations

import datetime as dt
import json
import pathlib
import tempfile
import threading
import time
import unittest
from decimal import Decimal

from app import db, state
from app.adapters import delta_client
from app.domain import regimes, sentinel
from app.engine import bootstrap, matcher, pipeline
from app.orchestrator import CandleRing, Orchestrator

UTC = dt.timezone.utc


def now():
    return dt.datetime.now(UTC).replace(microsecond=0)


def candle(index, symbol="BTCUSD"):
    base = now().replace(minute=(now().minute // 5) * 5,
                         second=0, microsecond=0)
    stamp = base - dt.timedelta(minutes=5 * (2016 - index))
    return delta_client.Candle(
        instrument_symbol=symbol, candle_open_at=stamp.strftime(
            "%Y-%m-%dT%H:%M:%S.000Z"),
        open_micro_usdt=100_000_000, high_micro_usdt=100_100_000,
        low_micro_usdt=99_900_000, close_micro_usdt=100_000_000,
        volume_micro_usdt=1_000_000)


def book(symbol="BTCUSD"):
    return matcher.OrderBook(
        symbol,
        bids=(matcher.BookLevel(99_900, 1_000),),
        asks=(matcher.BookLevel(100_100, 1_000),))


def oracle():
    return sentinel.OracleState(100_100_000, 100_000_000, Decimal("1"))


def portfolio():
    return sentinel.PortfolioState(
        100_000_000, 100_000_000, 100_000_000, 0, 0, 0, 100_000_000, 0)


class FakeFeed:
    def __init__(self):
        self.started = threading.Event()
        self.stopped = threading.Event()

    def run(self):
        self.started.set()
        self.stopped.wait(5)

    def stop(self):
        self.stopped.set()

    def close(self):
        self.stopped.set()


class FakePipeline:
    def __init__(self):
        self.calls = []

    def run_cycle(self, *args):
        self.calls.append(args)
        return pipeline.PipelineRunResult(
            0, 0, 0, False, args[1].regime_id, [], [])


class FakeClient:
    def __init__(self, candles=(), fail_times=0):
        self.candles = tuple(candles)
        self.fail_times = fail_times
        self.calls = []

    def fetch_candles(self, symbol, start, end):
        self.calls.append((symbol, start, end))
        if self.fail_times > 0:
            self.fail_times -= 1
            raise RuntimeError("public network unavailable")
        return self.candles


def five_minute_candles(count=200, end=None):
    end = (end or now()).replace(second=0, microsecond=0)
    end = end.replace(minute=(end.minute // 5) * 5)
    out = []
    for index in range(count):
        stamp = end - dt.timedelta(minutes=5 * (count - index))
        out.append(delta_client.Candle(
            instrument_symbol="BTCUSD",
            candle_open_at=stamp.strftime("%Y-%m-%dT%H:%M:%S.000Z"),
            open_micro_usdt=100_000_000, high_micro_usdt=100_100_000,
            low_micro_usdt=99_900_000, close_micro_usdt=100_000_000,
            volume_micro_usdt=1_000_000))
    return out


class CandleRingTests(unittest.TestCase):
    def setUp(self):
        self._raw = tempfile.TemporaryDirectory()
        self.conn = db.initialise(pathlib.Path(self._raw.name) / "sandwich.db")

    def tearDown(self):
        self.conn.close()
        self._raw.cleanup()

    def test_ring_and_database_are_capped_at_2016(self):
        ring = CandleRing(self.conn, "BTCUSD")
        added = sum(1 for index in range(2017) if ring.add(candle(index)))
        self.assertGreaterEqual(added, 2016)
        self.assertEqual(len(ring.bars()), 2016)
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM market_candles").fetchone()[0], 2016)
        hydrated = CandleRing(self.conn, "BTCUSD")
        self.assertEqual(hydrated.hydrate(), 2016)

    def test_duplicate_and_old_bars_are_ignored(self):
        ring = CandleRing(self.conn, "BTCUSD")
        first = candle(1)
        self.assertTrue(ring.add(first))
        self.assertFalse(ring.add(first))
        self.assertFalse(ring.add(candle(0)))

    def test_backfill_fills_an_older_gap(self):
        ring = CandleRing(self.conn, "BTCUSD")
        self.assertTrue(ring.add(candle(2000)))
        self.assertEqual(len(ring.bars()), 1)
        filled = ring.backfill([candle(i) for i in range(1900, 2001)])
        self.assertEqual(filled, 101)
        self.assertEqual(ring.bars()[0].candle_open_at,
                         candle(1900).candle_open_at)

    def test_non_five_minute_bar_is_rejected(self):
        ring = CandleRing(self.conn, "BTCUSD")
        bad = delta_client.Candle(
            instrument_symbol="BTCUSD",
            candle_open_at="2026-11-19T13:41:01.572Z",
            open_micro_usdt=100_000_000, high_micro_usdt=100_100_000,
            low_micro_usdt=99_900_000, close_micro_usdt=100_000_000,
            volume_micro_usdt=1_000_000)
        self.assertFalse(ring.add(bad))
        self.assertEqual(len(ring.bars()), 0)


class LifecycleTests(unittest.TestCase):
    def setUp(self):
        self._raw = tempfile.TemporaryDirectory()
        self.conn = db.initialise(pathlib.Path(self._raw.name) / "sandwich.db")
        bootstrap.ensure_account(self.conn)
        self.feed = FakeFeed()
        self.pipe = FakePipeline()
        self.orchestrator = Orchestrator(
            self.conn, ["BTCUSD"], sentinel.SentinelConfig(),
            matcher.MatcherConfig(illiquidity_step_bps_e8=0),
            feed_factory=lambda on_event: self.feed,
            proposal_pipeline=self.pipe,
            oracle_provider=oracle, portfolio_provider=portfolio,
            clock=now)

    def tearDown(self):
        self.orchestrator.sync_state(state.Power.POWER_OFF)
        self.conn.close()
        self._raw.cleanup()

    def test_power_off_has_zero_workers_and_stops_feed(self):
        self.orchestrator.sync_state(state.Power.POWER_OFF)
        self.assertEqual(self.orchestrator.worker_count, 0)
        self.orchestrator.sync_state(state.Power.POWER_ON)
        self.assertTrue(self.feed.started.wait(2))
        self.assertGreaterEqual(self.orchestrator.worker_count, 2)
        self.orchestrator.sync_state(state.Power.POWER_OFF)
        self.assertEqual(self.orchestrator.worker_count, 0)
        self.assertTrue(self.feed.stopped.is_set())
        self.assertEqual(self.orchestrator.rings, {})
        self.assertEqual(self.orchestrator.tickers, {})
        self.assertEqual(self.orchestrator.order_books, {})

    def test_feed_scope_retains_core_symbols_without_a_dynamic_selection(self):
        self.orchestrator.symbols = []
        scopes = self.orchestrator._feed_channel_symbols()
        self.assertIn("BTCUSD", scopes["v2/ticker"])
        self.assertIn("BTCUSD", scopes["candlestick_5m"])
        self.assertIn("BTCUSD", scopes["l2_updates"])

    def test_stale_feed_drops_open_l2_books(self):
        self.conn.execute(
            "INSERT INTO positions (reference, trade_id, exchange,"
            " instrument_symbol, underlying, instrument_type,"
            " settlement_currency, status, quantity, contract_multiplier,"
            " entry_price_micro_usdt, metadata_json)"
            " VALUES ('stale-book','stale-book','DELTA_INDIA','BTCUSD','BTC',"
            " 'PERP','USDT','OPEN',1,100000000,10000000,'{}')")
        try:
            self.orchestrator.order_books["BTCUSD"] = matcher.OrderBook(
                "BTCUSD", bids=(matcher.BookLevel(99_000_000, 10),),
                asks=(matcher.BookLevel(100_000_000, 10),))
            self.orchestrator.order_books["ETHUSD"] = matcher.OrderBook(
                "ETHUSD", bids=(matcher.BookLevel(9_000_000, 10),),
                asks=(matcher.BookLevel(9_100_000, 10),))
            self.assertTrue(self.orchestrator._feed_is_stale())
            self.assertEqual(self.orchestrator._drop_stale_open_books(), 1)
            self.assertNotIn("BTCUSD", self.orchestrator.order_books)
            self.assertIn("ETHUSD", self.orchestrator.order_books)
            self.orchestrator._last_event_at = time.monotonic()
            self.assertFalse(self.orchestrator._feed_is_stale())
        finally:
            self.conn.execute(
                "DELETE FROM positions WHERE trade_id='stale-book'")

    def test_closed_bar_recovery_only_scans_execution_symbols(self):
        orchestrator = Orchestrator(
            self.conn,
            ["BTCUSD", "ETHUSD", "SOLUSD", "XRPUSD", "ZZZUSD", "AAAUSD"],
            sentinel.SentinelConfig(),
            matcher.MatcherConfig(illiquidity_step_bps_e8=0),
            feed_factory=lambda on_event: FakeFeed(),
            proposal_pipeline=FakePipeline(),
            oracle_provider=oracle, portfolio_provider=portfolio,
            clock=now)
        try:
            self.assertEqual(
                orchestrator._recovery_symbols(),
                ["BTCUSD", "ETHUSD", "SOLUSD", "XRPUSD"])
        finally:
            orchestrator.sync_state(state.Power.POWER_OFF)

    def test_open_option_positions_are_not_hydrated_as_candles(self):
        expiry = (now() + dt.timedelta(hours=12)).strftime(
            "%Y-%m-%dT%H:%M:%S.000Z")
        for symbol, instrument_type, strike in (
                ("BTCUSD", "SPOT", None),
                ("C-BTC-100000", "CALL", 100_000_000)):
            self.conn.execute(
                "INSERT INTO instruments (instrument_symbol, exchange,"
                " underlying, instrument_type, settlement_currency,"
                " quote_currency, tick_size_micro_usdt,"
                " strike_price_micro_usdt, lot_size, contract_multiplier,"
                " expiry_at, is_active, trading_status)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,1,'operational')",
                (symbol, "DELTA_INDIA", "BTC", instrument_type, "USDT",
                 "USDT", 1000, strike, 1, 100_000_000,
                 expiry if strike else None))
        self.conn.execute(
            "INSERT INTO positions (reference, trade_id, exchange,"
            " instrument_symbol, underlying, instrument_type,"
            " settlement_currency, status, quantity, contract_multiplier,"
            " entry_price_micro_usdt, metadata_json)"
            " VALUES ('o','o','DELTA_INDIA','C-BTC-100000','BTC','CALL',"
            " 'USDT','OPEN',1,100000000,10000000,'{}')")
        self.orchestrator.tickers["BTCUSD"] = delta_client.Ticker(
            symbol="BTCUSD", mark_price_micro_usdt=100_000_000,
            index_price_micro_usdt=100_000_000,
            best_bid_micro_usdt=99_900_000, best_ask_micro_usdt=100_100_000,
            timestamp=expiry, turnover_24h_micro_usdt=1_000_000_000,
            open_interest_micro_usdt=1_000_000_000,
            bid_size_contracts=10, ask_size_contracts=10)
        selected = self.orchestrator._select_dynamic_universe()
        self.assertIn("BTCUSD", selected)
        self.assertNotIn("C-BTC-100000", selected)

    def test_feed_channels_are_scoped_without_losing_scanner_symbols(self):
        self.orchestrator.symbols = ("BTCUSD", "SOLUSD", "AVAXUSD")
        self.orchestrator._option_symbols = ["C-BTC-100000"]
        self.orchestrator._inr_symbols = ["BTC_INR"]
        self.conn.execute(
            "INSERT INTO positions (reference, trade_id, exchange,"
            " instrument_symbol, underlying, instrument_type,"
            " settlement_currency, status, quantity, contract_multiplier,"
            " entry_price_micro_usdt, metadata_json)"
            " VALUES ('o','o','DELTA_INDIA','P-ETH-1750','ETH','PUT',"
            " 'USDT','OPEN',1,100000000,10000000,'{}')")
        self.conn.execute(
            "INSERT INTO positions (reference, trade_id, exchange,"
            " instrument_symbol, underlying, instrument_type,"
            " settlement_currency, status, quantity, contract_multiplier,"
            " entry_price_micro_usdt, metadata_json)"
            " VALUES ('b','b','BINANCE_SPOT','BINANCE_SPOT:USDCUSDT',"
            " 'USDC','SPOT','USDT','OPEN',1,1,1000000,'{}')")
        scopes = self.orchestrator._feed_channel_symbols()
        self.assertIn("AVAXUSD", scopes["v2/ticker"])
        self.assertIn("AVAXUSD", scopes["candlestick_5m"])
        self.assertNotIn("AVAXUSD", scopes["l2_updates"])
        self.assertIn("BTCUSD", scopes["l2_updates"])
        self.assertIn("BTC_INR", scopes["l2_updates"])
        self.assertIn("C-BTC-100000", scopes["v2/ticker"])
        self.assertNotIn("C-BTC-100000", scopes["l2_updates"])
        self.assertIn("P-ETH-1750", scopes["l2_updates"])
        self.assertNotIn("C-BTC-100000", scopes["candlestick_5m"])
        self.assertNotIn("BINANCE_SPOT:USDCUSDT", scopes["v2/ticker"])
        self.assertNotIn("BINANCE_SPOT:USDCUSDT", scopes["l2_updates"])

    def test_bar_close_persists_regime_history(self):
        ring = self.orchestrator.rings.setdefault(
            "BTCUSD", CandleRing(self.conn, "BTCUSD"))
        for index in range(1, 161):
            ring.add(candle(index))
        self.orchestrator.sync_state(state.Power.AUTOTRADER_RUNNING)
        self.conn.execute("DELETE FROM market_regime_history")
        self.orchestrator.handle_event(candle(161))
        rows = self.conn.execute(
            "SELECT status, regime_id, matched_rule, bars_5m, indicators_json"
            " FROM market_regime_history").fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][0], "CLASSIFIED")
        self.assertEqual(rows[0][1], "REG-03")
        self.assertEqual(rows[0][3], 161)
        self.assertIn("adx", json.loads(rows[0][4]))

    def test_chain_snapshot_uses_real_instruments_books_and_tickers(self):
        expiry = (now() + dt.timedelta(hours=12)).strftime(
            "%Y-%m-%dT%H:%M:%S.000Z")
        for symbol, option_type, strike in (
                ("C-BTC-100000", "CALL", 100_000_000),
                ("P-BTC-100000", "PUT", 100_000_000),
                ("C-BTC-102000", "CALL", 102_000_000),
                ("P-BTC-102000", "PUT", 102_000_000)):
            self.conn.execute(
                "INSERT INTO instruments (instrument_symbol, underlying,"
                " instrument_type, settlement_currency, tick_size_micro_usdt,"
                " strike_price_micro_usdt, lot_size, contract_multiplier,"
                " expiry_at) VALUES (?,?,?,?,?,?,?,?,?)",
                (symbol, "BTC", option_type, "USDT", 1000, strike, 1,
                 100_000_000, expiry))
        self.orchestrator.order_books["C-BTC-100000"] = matcher.OrderBook(
            "C-BTC-100000",
            bids=(matcher.BookLevel(10_500_000, 4),),
            asks=(matcher.BookLevel(11_000_000, 6),))
        self.orchestrator.tickers["P-BTC-100000"] = delta_client.Ticker(
            symbol="P-BTC-100000", mark_price_micro_usdt=9_800_000,
            index_price_micro_usdt=100_000_000,
            best_bid_micro_usdt=9_500_000, best_ask_micro_usdt=10_000_000,
            timestamp=expiry)
        self.orchestrator.tickers["BTC"] = delta_client.Ticker(
            symbol="BTC", mark_price_micro_usdt=100_000_000,
            index_price_micro_usdt=100_000_000,
            best_bid_micro_usdt=None, best_ask_micro_usdt=None,
            timestamp=expiry)
        self.orchestrator.tickers["C-BTC-100000"] = delta_client.Ticker(
            symbol="C-BTC-100000", mark_price_micro_usdt=10_800_000,
            index_price_micro_usdt=100_000_000,
            best_bid_micro_usdt=10_500_000, best_ask_micro_usdt=11_000_000,
            timestamp=expiry, turnover_24h_micro_usdt=2_000_000_000_000,
            open_interest_micro_usdt=300_000_000_000,
            bid_size_contracts=4, ask_size_contracts=6)

        payload = self.orchestrator.chain_snapshot()
        self.assertEqual(payload["status"], "LIVE")
        self.assertEqual(payload["expiry_at"], expiry)
        self.assertEqual(len(payload["strikes"]), 2)
        first = payload["strikes"][0]
        self.assertEqual(first["strike"], "100")
        self.assertEqual(first["call_bid"], "10.5")
        self.assertEqual(first["call_ask"], "11")
        self.assertEqual(first["call_bid_size"], 4)
        self.assertEqual(first["put_bid"], "9.5")
        self.assertEqual(first["call_oi_micro_usdt"], 300_000_000_000)
        self.assertEqual(first["call_turnover_24h_micro_usdt"],
                         2_000_000_000_000)
        self.assertEqual(first["call_spread_bps"], "50.00")
        self.assertEqual(first["oi_micro_usdt"], 300_000_000_000)
        self.assertEqual(first["turnover_24h_micro_usdt"],
                         2_000_000_000_000)
        self.assertEqual(first["spread_bps"], "50.00")
        self.assertEqual(payload["underlying_index_micro_usdt"], 100_000_000)

    def test_bar_close_dispatches_only_when_running(self):
        ring = self.orchestrator.rings.setdefault(
            "BTCUSD", CandleRing(self.conn, "BTCUSD"))
        for index in range(1, 161):
            ring.add(candle(index))
        self.orchestrator.sync_state(state.Power.AUTOTRADER_RUNNING)
        self.orchestrator.handle_event(candle(161))
        self.assertEqual(len(self.pipe.calls), 1)
        self.assertEqual(self.pipe.calls[0][1].regime_id, "REG-03")
        self.orchestrator.sync_state(state.Power.TAKE_BREAK)
        self.orchestrator.handle_event(candle(161))
        self.assertEqual(len(self.pipe.calls), 1)

    def test_take_break_keeps_workers_but_disables_dispatch(self):
        self.orchestrator.sync_state(state.Power.AUTOTRADER_RUNNING)
        self.orchestrator.sync_state(state.Power.TAKE_BREAK)
        self.assertGreaterEqual(self.orchestrator.worker_count, 2)
        self.assertFalse(self.orchestrator._dispatch_enabled)

    def test_backfill_requests_exactly_seven_days(self):
        client = FakeClient(five_minute_candles(200))
        self.orchestrator._client = client
        self.orchestrator.rings["BTCUSD"] = CandleRing(self.conn, "BTCUSD")
        self.orchestrator._backfill_candles()
        self.assertEqual(len(client.calls), 1)
        _symbol, start, end = client.calls[0]
        self.assertEqual(end - start, 7 * 24 * 3600)
        self.assertGreaterEqual(
            len(self.orchestrator.rings["BTCUSD"].bars()), 160)
        self.assertLessEqual(
            len(self.orchestrator.rings["BTCUSD"].bars()), 2016)

    def test_hydration_failure_logs_and_stays_insufficient(self):
        client = FakeClient(fail_times=1)
        self.orchestrator._client = client
        self.orchestrator.rings["BTCUSD"] = CandleRing(self.conn, "BTCUSD")
        self.orchestrator._backfill_candles()
        self.assertEqual(len(self.orchestrator.rings["BTCUSD"].bars()), 0)
        row = self.conn.execute(
            "SELECT level, subsystem FROM system_logs"
            " ORDER BY id DESC LIMIT 1").fetchone()
        self.assertEqual(tuple(row), ("WARNING", "hydration"))
        events = self.orchestrator.telemetry_snapshot()["events"]
        self.assertTrue(any(
            event["accent"] == "amber"
            and "Hydration Warning: Public REST retry scheduled"
            in event["message"]
            for event in events))

    def test_repeated_hydration_failure_is_parked_after_one_warning(self):
        client = FakeClient(fail_times=100)
        self.orchestrator._client = client
        self.orchestrator.rings["BTCUSD"] = CandleRing(self.conn, "BTCUSD")
        self.orchestrator._backfill_candles()
        self.orchestrator._backfill_candles()
        warnings = self.conn.execute(
            "SELECT COUNT(*) FROM system_logs"
            " WHERE level='WARNING' AND subsystem='hydration'").fetchone()[0]
        self.assertEqual(warnings, 1)
        calls = len(client.calls)
        self.orchestrator._backfill_candles()
        self.assertEqual(len(client.calls), calls,
                         "parked symbol must not be retried every sweep")

    def test_hydration_completion_emits_cyan_event(self):
        client = FakeClient(five_minute_candles(200))
        self.orchestrator._client = client
        self.orchestrator.rings["BTCUSD"] = CandleRing(self.conn, "BTCUSD")
        self.orchestrator._backfill_candles()
        events = self.orchestrator.telemetry_snapshot()["events"]
        matches = [event for event in events
                   if event["message"].startswith("Public Hydration:")]
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0]["accent"], "cyan")
        self.assertIn("five-minute bars ingested for BTC", matches[0]["message"])

    def test_telemetry_snapshot_reads_live_feed_and_caps(self):
        self.orchestrator.sync_state(state.Power.POWER_ON)
        ring = self.orchestrator.rings.setdefault(
            "BTCUSD", CandleRing(self.conn, "BTCUSD"))
        for index in range(1, 161):
            ring.add(candle(index))
        stamp = now().strftime("%Y-%m-%dT%H:%M:%S.000Z")
        self.orchestrator.handle_event(delta_client.Ticker(
            symbol="BTCUSD", mark_price_micro_usdt=100_000_000,
            index_price_micro_usdt=100_000_000,
            best_bid_micro_usdt=99_900_000,
            best_ask_micro_usdt=100_100_000, timestamp=stamp))
        payload = self.orchestrator.telemetry_snapshot()
        self.assertEqual(payload["engine"]["power"], "POWER_ON")
        self.assertEqual(payload["engine"]["autotrader"], "STOPPED")
        self.assertEqual(payload["engine"]["paper_balance_micro_usdt"],
                         10_000_000_000)
        self.assertEqual(payload["engine"]["paper_balance_text"], "10000")
        self.assertEqual(payload["feed"]["status"], "CONNECTED")
        self.assertEqual(payload["feed"]["pulse"], 1)
        self.assertIsNotNone(payload["feed"]["latency_ms"])
        self.assertEqual(payload["ring"]["btc_bars"], 160)
        self.assertEqual(payload["ring"]["warmup"], "SATISFIED")
        self.assertEqual(payload["caps"]["open_positions"], 0)
        self.assertEqual(payload["caps"]["open_positions_limit"], 20)
        self.assertEqual(payload["caps"]["daily_limit"], 50)
        self.assertEqual(payload["caps"]["vega_cap_text"], "5.0")

    def test_telemetry_does_not_show_a_stale_classified_regime(self):
        self.conn.execute(
            "INSERT INTO market_regime_history (instrument_symbol,"
            " candle_open_at, status, regime_id, matched_rule, bars_5m,"
            " indicators_json, evaluated_at)"
            " VALUES ('BTCUSD','2026-11-19T17:15:00.000Z','CLASSIFIED',"
            " 'REG-02','G4',2016,'{}','2026-11-19T17:15:01.000Z')")
        self.orchestrator.current_regime = regimes.RegimeEvaluation(
            regime_id=None, regime_name=regimes.INSUFFICIENT,
            gate_matched="G7", bar_count=2016, adx=None, plus_di=None,
            minus_di=None, ema_20=None, ema_slope=None, atr_14=None,
            atr_percentile=None, bbw_percentile=None, in_squeeze=False)
        payload = self.orchestrator.telemetry_snapshot()
        self.assertIsNone(payload["scan"]["regime_id"])

    def test_pipeline_events_are_formatted_for_toasts(self):
        class ReportingPipeline:
            def run_cycle(self, *args):
                return pipeline.PipelineRunResult(
                    1, 1, 1, False, "REG-03", ["STRAT-01:BTC:SAME:exp"],
                    vetoed_candidates=[{
                        "candidate_id": "STRAT-03:BTC:SAME:exp",
                        "strategy_id": "STRAT-03",
                        "gate_id": "GATE-3", "reason": "MARGIN_LIMIT"}],
                    triggered_candidates=[{
                        "candidate_id": "STRAT-01:BTC:SAME:exp",
                        "strategy_id": "STRAT-01", "underlying": "BTC",
                        "trigger_names": ["ema_cross"]}],
                    executed_trades=[{
                        "candidate_id": "STRAT-01:BTC:SAME:exp",
                        "strategy_id": "STRAT-01",
                        "instrument_symbol": "C-BTC-100000",
                        "quantity": 1,
                        "fill_price_micro_usdt": 10_500_000}])

        self.orchestrator._pipeline = ReportingPipeline()
        ring = self.orchestrator.rings.setdefault(
            "BTCUSD", CandleRing(self.conn, "BTCUSD"))
        for index in range(1, 161):
            ring.add(candle(index))
        self.orchestrator.sync_state(state.Power.AUTOTRADER_RUNNING)
        self.orchestrator.handle_event(candle(161))
        messages = [event["message"] for event in
                    self.orchestrator.telemetry_snapshot()["events"]]
        self.assertIn(
            "Trigger Hit: STRAT-01 conditions satisfied on 5m MarketView",
            messages)
        self.assertIn(
            "Gate Veto: STRAT-03 blocked by Layer 4 (GATE-3: MARGIN_LIMIT)",
            messages)
        self.assertIn(
            "Paper Entry: STRAT-01 | C-BTC-100000 | 1 @ 10.5 USDT",
            messages)

    def test_hydration_retries_on_next_sweep(self):
        client = FakeClient(five_minute_candles(200), fail_times=1)
        self.orchestrator._client = client
        self.orchestrator._running = True
        self.orchestrator.rings["BTCUSD"] = CandleRing(self.conn, "BTCUSD")
        self.orchestrator._ensure_hydration()
        self.assertEqual(len(self.orchestrator.rings["BTCUSD"].bars()), 0)
        self.orchestrator._ensure_hydration()
        self.assertGreaterEqual(
            len(self.orchestrator.rings["BTCUSD"].bars()), 160)
        self.assertEqual(len(client.calls), 2)

    def test_horology_sweep_closes_expired_position(self):
        self.conn.execute(
            "INSERT INTO positions (reference, trade_id, instrument_symbol,"
            " underlying, instrument_type, settlement_currency,"
            " strike_price_micro_usdt, contract_multiplier, lot_size,"
            " status, quantity, entry_price_micro_usdt, premium_micro_usdt,"
            " fees_micro_usdt, funding_micro_usdt, metadata_json, opened_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            ("p-ref", "p-trade", "BTCUSD", "BTC", "CALL", "USDT",
             100_000_000, 100_000, 1, "OPEN", 1, 100_000, 100_000, 0, 0,
             '{"strategy_id":"STRAT-01","regime_id":"REG-01",'
             '"expiry_at":"2026-11-20T08:00:00.000Z",'
             '"side":"BUY","option_type":"CALL",'
             '"underlying_mark_micro_usdt":100000000,'
             '"entry_gst_micro_usdt":0,"r_plan_micro_usdt":1000000}',
             (now() - dt.timedelta(hours=5)).strftime(
                 "%Y-%m-%dT%H:%M:%S.000Z")))
        self.orchestrator.order_books["BTCUSD"] = book("BTCUSD")
        closed = self.orchestrator.run_horology_sweep(now())
        self.assertEqual(closed, 1)
        self.assertEqual(self.conn.execute(
            "SELECT status FROM positions WHERE reference='p-ref'").fetchone()[0],
            "CLOSED")
        messages = [event["message"] for event in
                    self.orchestrator.telemetry_snapshot()["events"]]
        self.assertTrue(any(
            message.startswith("Settled: STRAT-01 | P&L: ")
            and " USDT (" in message and "R) → " in message
            for message in messages))


if __name__ == "__main__":
    unittest.main()


class MultiUnderlyingTests(unittest.TestCase):
    """BTC, ETH, SOL and XRP are evaluated independently and exactly once."""

    def setUp(self):
        self._raw = tempfile.TemporaryDirectory()
        self.conn = db.initialise(pathlib.Path(self._raw.name) / "sandwich.db")
        bootstrap.ensure_account(self.conn)
        self.feed = FakeFeed()
        self.pipe = FakePipeline()
        self.orchestrator = Orchestrator(
            self.conn, ["BTCUSD", "ETHUSD", "SOLUSD", "XRPUSD"],
            sentinel.SentinelConfig(),
            matcher.MatcherConfig(illiquidity_step_bps_e8=0),
            feed_factory=lambda on_event: self.feed,
            proposal_pipeline=self.pipe,
            oracle_provider=oracle, portfolio_provider=portfolio,
            clock=now)
        self.orchestrator.sync_state(state.Power.AUTOTRADER_RUNNING)
        for symbol in self.orchestrator.symbols:
            ring = self.orchestrator.rings.setdefault(
                symbol, CandleRing(self.conn, symbol))
            for index in range(1, 161):
                ring.add(candle(index, symbol))
            self.orchestrator._on_bar(symbol)
        self.pipe.calls.clear()

    def tearDown(self):
        self.orchestrator.sync_state(state.Power.POWER_OFF)
        self.conn.close()
        self._raw.cleanup()

    def test_each_closed_bar_triggers_one_cycle_per_instrument(self):
        for symbol in ("BTCUSD", "ETHUSD", "SOLUSD", "XRPUSD"):
            self.orchestrator.handle_event(candle(161, symbol))
        # A duplicate replay of the same bar cannot trigger another cycle.
        self.orchestrator.handle_event(candle(161, "BTCUSD"))
        self.assertEqual(len(self.pipe.calls), 4)
        self.assertTrue(all(call[8] is None for call in self.pipe.calls))
        seen = set()
        for call in self.pipe.calls:
            self.assertEqual(len(call[6]), 1)
            seen.update(call[6])
        self.assertEqual(seen, {
            "DELTA_INDIA:BTC", "DELTA_INDIA:ETH",
            "DELTA_INDIA:SOL", "DELTA_INDIA:XRP"})

    def test_recovery_catch_up_evaluates_a_missed_bar_only_once(self):
        client = FakeClient(five_minute_candles(10))
        self.orchestrator._client = client
        # Force the ring to look stale by clearing one symbol's live bars.
        self.orchestrator.rings["BTCUSD"]._bars.clear()
        self.orchestrator.rings["BTCUSD"].hydrate()
        first = self.orchestrator._catch_up_closed_bars()
        second = self.orchestrator._catch_up_closed_bars()
        self.assertGreaterEqual(first, 1)
        self.assertEqual(second, 0)

    def test_unoracled_dynamic_symbol_is_skipped_and_logged_once(self):
        orchestrator = Orchestrator(
            self.conn, ["ARIAUSD"], sentinel.SentinelConfig(),
            matcher.MatcherConfig(illiquidity_step_bps_e8=0),
            feed_factory=lambda on_event: FakeFeed(),
            proposal_pipeline=self.pipe,
            portfolio_provider=portfolio, clock=now,
            primary_symbol="ARIAUSD")
        ring = orchestrator.rings.setdefault(
            "ARIAUSD", CandleRing(self.conn, "ARIAUSD"))
        for index in range(1, 161):
            ring.add(candle(index, "ARIAUSD"))
        orchestrator._running = True
        orchestrator._dispatch_enabled = True
        orchestrator._power = state.Power.AUTOTRADER_RUNNING
        self.pipe.calls.clear()
        before = self.conn.execute(
            "SELECT COUNT(*) FROM system_logs"
            " WHERE message = 'dispatch unavailable'").fetchone()[0]
        orchestrator.handle_event(candle(161, "ARIAUSD"))
        orchestrator.handle_event(candle(162, "ARIAUSD"))
        after = self.conn.execute(
            "SELECT COUNT(*) FROM system_logs"
            " WHERE message = 'dispatch unavailable'").fetchone()[0]
        # A dynamic Delta perp has no frozen oracle: one warning, no dispatch.
        self.assertEqual(after - before, 1)
        self.assertEqual(self.pipe.calls, [])
        row = self.conn.execute(
            "SELECT metadata_json FROM system_logs"
            " WHERE message = 'dispatch unavailable'"
            " ORDER BY id DESC LIMIT 1").fetchone()
        self.assertIn('"retry_seconds": 1800', row[0])
