"""Unit tests for lifecycle-gated orchestration, candle rings and sweeps."""
from __future__ import annotations

import datetime as dt
import json
import pathlib
import tempfile
import threading
import unittest
from decimal import Decimal

from app import db, state
from app.adapters import delta_client
from app.domain import sentinel
from app.engine import bootstrap, matcher, pipeline
from app.orchestrator import CandleRing, Orchestrator

UTC = dt.timezone.utc


def now():
    return dt.datetime.now(UTC).replace(microsecond=0)


def candle(index, symbol="BTCUSD"):
    stamp = (now() - dt.timedelta(seconds=2016 - index)).strftime(
        "%Y-%m-%dT%H:%M:%S.000Z")
    return delta_client.Candle(
        instrument_symbol=symbol, candle_open_at=stamp,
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
    end = end or now()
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
        for index in range(2017):
            self.assertTrue(ring.add(candle(index)))
        self.assertEqual(len(ring.bars()), 2016)
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM market_candles").fetchone()[0], 2016)
        hydrated = CandleRing(self.conn, "BTCUSD")
        self.assertEqual(hydrated.hydrate(), 2016)

    def test_duplicate_and_old_bars_are_ignored(self):
        ring = CandleRing(self.conn, "BTCUSD")
        first = candle(0)
        self.assertTrue(ring.add(first))
        self.assertFalse(ring.add(first))
        self.assertFalse(ring.add(candle(-1)))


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

    def test_bar_close_persists_regime_history(self):
        ring = self.orchestrator.rings.setdefault(
            "BTCUSD", CandleRing(self.conn, "BTCUSD"))
        for index in range(160):
            ring.add(candle(index))
        self.orchestrator.sync_state(state.Power.AUTOTRADER_RUNNING)
        self.conn.execute("DELETE FROM market_regime_history")
        self.orchestrator.handle_event(candle(160))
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

    def test_bar_close_dispatches_only_when_running(self):
        ring = self.orchestrator.rings.setdefault(
            "BTCUSD", CandleRing(self.conn, "BTCUSD"))
        for index in range(160):
            ring.add(candle(index))
        self.orchestrator.sync_state(state.Power.AUTOTRADER_RUNNING)
        self.orchestrator.handle_event(candle(160))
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


if __name__ == "__main__":
    unittest.main()
