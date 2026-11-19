"""Lifecycle-gated live market orchestration.

Owns the public Delta feed, the 2,016-bar candle ring, 5-minute regime
evaluation, forward pipeline dispatch and the 30-second horology sweeper.

Workers exist only while PowerGate is not ``POWER_OFF``. The class never starts
a socket or thread during ``POWER_OFF`` and registers every worker in the
existing ``ResourceRegistry`` for deterministic teardown.
"""
from __future__ import annotations

import datetime as dt
import json
import sqlite3
import threading
from collections import deque
from decimal import Decimal
from typing import Any, Callable, Deque, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from app import state, web
from app.adapters import delta_client
from app.domain import regimes, sentinel, strategies
from app.engine import horology, matcher, pipeline

UTC = dt.timezone.utc
MAX_BARS = 2016
SWEEP_SECONDS = 30
CHANNELS = ("v2/ticker", "l2_updates", "candlestick_5m")


def _utc(value: dt.datetime, field: str) -> dt.datetime:
    if not isinstance(value, dt.datetime):
        raise ValueError("{0} must be a datetime".format(field))
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _iso(value: dt.datetime) -> str:
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


class CandleRing:
    """Per-instrument rolling five-minute bar ring and SQLite sync."""

    def __init__(self, conn: sqlite3.Connection, instrument_symbol: str,
                 max_bars: int = MAX_BARS) -> None:
        self.conn = conn
        self.instrument_symbol = instrument_symbol
        self.max_bars = max_bars
        self._bars: Deque[regimes.Bar] = deque(maxlen=max_bars)

    def hydrate(self) -> int:
        rows = self.conn.execute(
            "SELECT candle_open_at, open_micro_usdt, high_micro_usdt,"
            " low_micro_usdt, close_micro_usdt, volume_micro_usdt"
            " FROM market_candles WHERE instrument_symbol = ?"
            " AND bar_seconds = 300 ORDER BY candle_open_at DESC LIMIT ?",
            (self.instrument_symbol, self.max_bars)).fetchall()
        self._bars.clear()
        for row in reversed(rows):
            self._bars.append(regimes.Bar(
                candle_open_at=row[0], open=Decimal(row[1]),
                high=Decimal(row[2]), low=Decimal(row[3]),
                close=Decimal(row[4]), volume=Decimal(row[5])))
        return len(self._bars)

    def add(self, candle: delta_client.Candle) -> bool:
        if candle.bar_seconds != 300:
            return False
        if self._bars and candle.candle_open_at <= self._bars[-1].candle_open_at:
            return False
        underlying = None
        if candle.instrument_symbol.startswith(("C-", "P-")):
            parts = candle.instrument_symbol.split("-")
            if len(parts) > 1:
                underlying = parts[1]
        elif candle.instrument_symbol.startswith("BTC"):
            underlying = "BTC"
        elif candle.instrument_symbol.startswith("ETH"):
            underlying = "ETH"
        if underlying not in ("BTC", "ETH"):
            return False
        try:
            cursor = self.conn.execute(
                "INSERT OR IGNORE INTO market_candles"
                " (instrument_symbol, underlying, candle_open_at,"
                " open_micro_usdt, high_micro_usdt, low_micro_usdt,"
                " close_micro_usdt, volume_micro_usdt, bar_seconds)"
                " VALUES (?,?,?,?,?,?,?,?,?)",
                (self.instrument_symbol, underlying,
                 candle.candle_open_at, candle.open_micro_usdt,
                 candle.high_micro_usdt, candle.low_micro_usdt,
                 candle.close_micro_usdt, candle.volume_micro_usdt, 300))
        except sqlite3.IntegrityError:
            return False
        if cursor.rowcount == 0:
            return False
        self._bars.append(regimes.Bar(
            candle_open_at=candle.candle_open_at,
            open=Decimal(candle.open_micro_usdt),
            high=Decimal(candle.high_micro_usdt),
            low=Decimal(candle.low_micro_usdt),
            close=Decimal(candle.close_micro_usdt),
            volume=Decimal(candle.volume_micro_usdt)))
        return True

    def bars(self) -> Tuple[regimes.Bar, ...]:
        return tuple(self._bars)


class Orchestrator:
    """Single lifecycle owner for feed, rings, dispatch and sweeps."""

    def __init__(self, conn: sqlite3.Connection, symbols: Sequence[str],
                 sentinel_config: sentinel.SentinelConfig,
                 matcher_config: matcher.MatcherConfig,
                 feed_factory: Optional[Callable[[Callable[[Any], None]], Any]] = None,
                 proposal_pipeline: Optional[pipeline.ForwardExecutionPipeline] = None,
                 oracle_provider: Optional[Callable[[], sentinel.OracleState]] = None,
                 portfolio_provider: Optional[Callable[[], sentinel.PortfolioState]] = None,
                 directions: Optional[Mapping[str, str]] = None,
                 clock: Optional[Callable[[], dt.datetime]] = None) -> None:
        self.conn = conn
        self.symbols = tuple(symbols)
        self.sentinel_config = sentinel_config
        self.matcher_config = matcher_config
        self.rings: Dict[str, CandleRing] = {}
        self.tickers: Dict[str, delta_client.Ticker] = {}
        self.order_books: Dict[str, matcher.OrderBook] = {}
        self.current_regime: Optional[regimes.RegimeEvaluation] = None
        self.last_pipeline_result: Optional[pipeline.PipelineRunResult] = None
        self.resources = web.ResourceRegistry()
        self._feed_factory = feed_factory or self._default_feed
        self._pipeline = proposal_pipeline
        self._oracle_provider = oracle_provider
        self._portfolio_provider = portfolio_provider
        self._directions = dict(directions or {})
        if self._pipeline is None:
            self._pipeline = pipeline.ForwardExecutionPipeline(
                conn, sentinel_config, matcher_config,
                tickers=self.tickers, directions=self._directions)
        self._clock = clock or (lambda: dt.datetime.now(UTC))
        self._power = state.Power.POWER_OFF
        self._dispatch_enabled = False
        self._feed = None
        self._feed_thread: Optional[threading.Thread] = None
        self._sweep_thread: Optional[threading.Thread] = None
        self._sweep_stop = threading.Event()

    def _default_feed(self, on_event: Callable[[Any], None]):
        return delta_client.DeltaWebSocketFeed(
            list(CHANNELS), self.symbols, on_event=on_event)

    @property
    def worker_count(self) -> int:
        return len(self.resources)

    def _start_workers(self) -> None:
        if self._feed_thread is not None or self._sweep_thread is not None:
            return
        for symbol in self.symbols:
            self.rings.setdefault(symbol, CandleRing(self.conn, symbol)).hydrate()
        if self.symbols:
            self._feed = self._feed_factory(self.handle_event)
            self._feed_thread = threading.Thread(
                target=self._feed.run, daemon=True, name="sandwich-feed")
            self.resources.register("feed", self._stop_feed)
            self._feed_thread.start()
        self._sweep_stop = threading.Event()
        self._sweep_thread = threading.Thread(
            target=self._sweep_loop, daemon=True, name="sandwich-sweeper")
        self.resources.register("sweeper", self._sweep_stop.set)
        self._sweep_thread.start()

    def _stop_feed(self) -> None:
        if self._feed is None:
            return
        stop = getattr(self._feed, "stop", None)
        if callable(stop):
            try:
                stop()
            except Exception:
                pass
        close = getattr(self._feed, "close", None)
        if callable(close):
            try:
                close()
            except Exception:
                pass

    def _stop_workers(self) -> None:
        self._sweep_stop.set()
        self.resources.teardown()
        current = threading.current_thread()
        for thread in (self._feed_thread, self._sweep_thread):
            if thread is not None and thread is not current:
                thread.join(5)
        self._feed = None
        self._feed_thread = None
        self._sweep_thread = None

    def sync_state(self, power: state.Power) -> None:
        if not isinstance(power, state.Power):
            raise ValueError("power must be a Power state")
        if power is state.Power.POWER_OFF:
            self._dispatch_enabled = False
            self._stop_workers()
            self._power = power
            return
        if self._feed_thread is None or self._sweep_thread is None:
            self._start_workers()
        self._power = power
        self._dispatch_enabled = power is state.Power.AUTOTRADER_RUNNING

    def _sweep_loop(self) -> None:
        while not self._sweep_stop.wait(SWEEP_SECONDS):
            try:
                self.run_horology_sweep()
            except Exception:
                continue

    def handle_event(self, event: Any) -> None:
        if isinstance(event, delta_client.Candle):
            ring = self.rings.setdefault(
                event.instrument_symbol,
                CandleRing(self.conn, event.instrument_symbol))
            if ring.add(event):
                self._on_bar(event.instrument_symbol)
            return
        if isinstance(event, delta_client.Ticker):
            self.tickers[event.symbol] = event
            return
        if isinstance(event, delta_client.OrderBook):
            self.order_books[event.symbol] = event

    def _on_bar(self, symbol: str) -> None:
        ring = self.rings.get(symbol)
        if ring is None:
            return
        self.current_regime = regimes.evaluate_regime(ring.bars())
        if (not self._dispatch_enabled
                or self._power is not state.Power.AUTOTRADER_RUNNING
                or self.current_regime.regime_id is None
                or self._pipeline is None
                or self._oracle_provider is None
                or self._portfolio_provider is None):
            return
        try:
            oracle = self._oracle_provider()
            portfolio = self._portfolio_provider()
            self.last_pipeline_result = self._pipeline.run_cycle(
                self._clock(), self.current_regime, self.order_books,
                oracle, portfolio)
        except Exception:
            self.last_pipeline_result = None

    def run_horology_sweep(self,
                           current_time_utc: Optional[dt.datetime] = None) -> int:
        now = _utc(current_time_utc or self._clock(), "current_time_utc")
        rows = self.conn.execute(
            "SELECT id, reference, trade_id, instrument_symbol, opened_at,"
            " metadata_json FROM positions WHERE status <> 'CLOSED'"
            " ORDER BY trade_id, id").fetchall()
        grouped: Dict[str, List[sqlite3.Row]] = {}
        for row in rows:
            grouped.setdefault(row[2], []).append(row)
        closed = 0
        for trade_id, trade_rows in grouped.items():
            try:
                metadata = json.loads(trade_rows[0][5] or "{}")
                strategy_id = metadata.get("strategy_id")
                expiry_raw = metadata.get("expiry_at")
                if not strategy_id or not expiry_raw:
                    continue
                opened = min(_utc(dt.datetime.fromisoformat(
                    row[4].replace("Z", "+00:00")), "opened_at")
                    for row in trade_rows)
                expiry = _utc(dt.datetime.fromisoformat(
                    expiry_raw.replace("Z", "+00:00")), "contract_expiry")
                check = horology.evaluate_position_horology(
                    strategy_id, opened, expiry, now)
                if not check.should_close:
                    continue
                prices = {}
                for row in trade_rows:
                    book = self.order_books.get(row[3])
                    pos_meta = json.loads(row[5] or "{}")
                    side = pos_meta.get("side")
                    if book is None or side not in ("BUY", "SELL"):
                        raise ValueError("missing exit book")
                    best_bid = max(level.price_micro_usdt for level in book.bids)
                    best_ask = min(level.price_micro_usdt for level in book.asks)
                    prices[row[1]] = best_bid if side == "BUY" else best_ask
                matcher.settle_parent(
                    self.conn, trade_id, prices, self.matcher_config)
                closed += 1
            except Exception:
                continue
        return closed


__all__ = [
    "UTC", "MAX_BARS", "SWEEP_SECONDS", "CHANNELS", "CandleRing",
    "Orchestrator",
]
