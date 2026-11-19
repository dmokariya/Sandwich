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


def _price(micro_usdt: int) -> str:
    value = (Decimal(micro_usdt) / Decimal(1_000_000)).quantize(
        Decimal("0.000001"))
    return format(value.normalize(), "f")


class CandleRing:
    """Per-instrument rolling five-minute bar ring and SQLite sync."""

    def __init__(self, conn: sqlite3.Connection, instrument_symbol: str,
                 max_bars: int = MAX_BARS,
                 lock: Optional[threading.RLock] = None) -> None:
        self.conn = conn
        self.instrument_symbol = instrument_symbol
        self.max_bars = max_bars
        self._lock = lock or threading.RLock()
        self._bars: Deque[regimes.Bar] = deque(maxlen=max_bars)

    def hydrate(self) -> int:
        with self._lock:
            return self._hydrate_locked()

    def _hydrate_locked(self) -> int:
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
        with self._lock:
            return self._add_locked(candle)

    def _add_locked(self, candle: delta_client.Candle) -> bool:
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
                 on_update: Optional[Callable[[], None]] = None,
                 db_lock: Optional[threading.RLock] = None,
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
        self._on_update = on_update
        self._db_lock = db_lock or threading.RLock()
        self._last_regime: Dict[str, Optional[str]] = {}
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
            self.rings.setdefault(
                symbol, CandleRing(self.conn, symbol, lock=self._db_lock)).hydrate()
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
                CandleRing(self.conn, event.instrument_symbol,
                           lock=self._db_lock))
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
        self._record_regime(symbol, ring, self.current_regime)
        self._notify()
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

    def _record_regime(self, symbol: str, ring: CandleRing,
                       evaluation: regimes.RegimeEvaluation) -> None:
        """Persist the evaluation so the dashboard reads genuine history."""
        bars = ring.bars()
        if not bars:
            return
        indicators = {
            key: (None if getattr(evaluation, key) is None
                  else str(getattr(evaluation, key)))
            for key in ("adx", "plus_di", "minus_di", "ema_20", "ema_slope",
                        "atr_14", "atr_percentile", "bbw_percentile")
        }
        previous = self._last_regime.get(symbol)
        try:
            with self._db_lock:
                self.conn.execute(
                    "INSERT OR IGNORE INTO market_regime_history"
                    " (instrument_symbol, candle_open_at, status, regime_id,"
                    " matched_rule, bars_5m, feed_latency_ms, indicators_json,"
                    " previous_regime_id, transition_flag, evaluated_at)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (symbol, bars[-1].candle_open_at,
                     "CLASSIFIED" if evaluation.regime_id else "INSUFFICIENT_DATA",
                     evaluation.regime_id, evaluation.gate_matched,
                     len(bars), None, json.dumps(indicators, sort_keys=True),
                     previous,
                     1 if previous and previous != evaluation.regime_id else 0,
                     _iso(self._clock())))
        except sqlite3.Error:
            return
        self._last_regime[symbol] = evaluation.regime_id

    def _notify(self) -> None:
        if self._on_update is None:
            return
        try:
            self._on_update()
        except Exception:
            pass

    def chain_snapshot(self, max_strikes: int = 9) -> Dict[str, object]:
        """Nearest-expiry option chain built only from real instruments/books."""
        with self._db_lock:
            return self._chain_snapshot_locked(max_strikes)

    def _chain_snapshot_locked(self, max_strikes: int) -> Dict[str, object]:
        now = _utc(self._clock(), "clock")
        rows = self.conn.execute(
            "SELECT instrument_symbol, underlying, instrument_type,"
            " strike_price_micro_usdt, expiry_at FROM instruments"
            " WHERE is_active=1 AND expiry_at IS NOT NULL"
            " AND instrument_type IN ('CALL', 'PUT') ORDER BY expiry_at,"
            " strike_price_micro_usdt").fetchall()
        if not rows:
            return {"status": "NO_LIVE_FEED", "expiry_at": None, "strikes": []}
        live = [row for row in rows if _utc(dt.datetime.fromisoformat(
            row[4].replace("Z", "+00:00")), "expiry_at") > now]
        if not live:
            return {"status": "NO_LIVE_FEED", "expiry_at": None, "strikes": []}
        expiry_at = min(row[4] for row in live)
        selected = [row for row in live if row[4] == expiry_at]
        strikes = sorted({row[3] for row in selected})
        if not strikes:
            return {"status": "NO_LIVE_FEED", "expiry_at": expiry_at,
                    "strikes": []}
        underlying = selected[0][1]
        ticker = self.tickers.get(underlying)
        reference = ticker.index_price_micro_usdt if ticker else None
        if reference is None:
            reference = strikes[len(strikes) // 2]
        if len(strikes) > max_strikes:
            centre = min(strikes, key=lambda value: abs(value - reference))
            index = strikes.index(centre)
            half = max_strikes // 2
            low = max(0, min(index - half, len(strikes) - max_strikes))
            strikes = strikes[low:low + max_strikes]
        by_key = {(row[3], row[2]): row[0] for row in selected}
        chain = []
        priced = 0
        for strike in strikes:
            item = {"strike": _price(strike)}
            for option_type, prefix in (("CALL", "call"), ("PUT", "put")):
                symbol = by_key.get((strike, option_type))
                bid, ask, bid_size, ask_size = self._quote(symbol)
                if bid is not None or ask is not None:
                    priced += 1
                item[prefix + "_bid"] = None if bid is None else _price(bid)
                item[prefix + "_ask"] = None if ask is None else _price(ask)
                item[prefix + "_bid_size"] = bid_size
                item[prefix + "_ask_size"] = ask_size
            chain.append(item)
        return {
            "status": "LIVE" if priced else "NO_LIVE_FEED",
            "expiry_at": expiry_at,
            "underlying": underlying,
            "strikes": chain,
        }

    def _quote(self, symbol: Optional[str]) -> Tuple[
            Optional[int], Optional[int], int, int]:
        if not symbol:
            return None, None, 0, 0
        book = self.order_books.get(symbol)
        if book is not None and book.bids and book.asks:
            return (book.bids[0].price_micro_usdt,
                    book.asks[0].price_micro_usdt,
                    book.bids[0].size_contracts,
                    book.asks[0].size_contracts)
        ticker = self.tickers.get(symbol)
        if ticker is None:
            return None, None, 0, 0
        return ticker.best_bid_micro_usdt, ticker.best_ask_micro_usdt, 0, 0

    def run_horology_sweep(self,
                           current_time_utc: Optional[dt.datetime] = None) -> int:
        with self._db_lock:
            return self._run_horology_sweep_locked(current_time_utc)

    def _run_horology_sweep_locked(
            self, current_time_utc: Optional[dt.datetime] = None) -> int:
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
        if closed:
            self._notify()
        return closed


__all__ = [
    "UTC", "MAX_BARS", "SWEEP_SECONDS", "CHANNELS", "CandleRing",
    "Orchestrator",
]
