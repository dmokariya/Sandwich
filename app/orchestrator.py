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
import time
from collections import deque
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Callable, Deque, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from app import logbook, state, web
from app.adapters import delta_client
from app.domain import intelligence, regimes, sentinel, strategies, signals, universe, venue, venues, wallet
from app.engine import bootstrap, direct, funnel, horology, matcher, pipeline, position_manager

# Reverse map for ring symbols (BTCUSD -> BTC). Exact keys only: a prefix rule
# mis-files ETHFIUSD as ETH.
_PERP_UNDERLYING_BY_SYMBOL = {
    symbol: asset for asset, symbol in universe.PERPETUAL_SYMBOLS.items()
}
_SPOT_UNDERLYING_BY_SYMBOL = {
    symbol: asset for asset, symbol in universe.SPOT_SYMBOLS.items()
}

UTC = dt.timezone.utc
MAX_BARS = 2016
SWEEP_SECONDS = 30
CHANNELS = ("v2/ticker", "l2_updates", "candlestick_5m")
EVENT_LIMIT = 40
IST_LABEL = "Asia/Kolkata"
# How long an unoracled symbol is skipped before another dispatch attempt.
# The primary execution underlyings retry quickly; a Delta perp outside the
# frozen register can never resolve an oracle, so it is parked for 30 minutes.
DISPATCH_RETRY_PRIMARY = 60.0
HYDRATION_BATCH = 4
# Closed-bar recovery is a reconnection path, not a full-universe scan. Bound
# it so one sweep can never starve the HTTP server or the feed thread after a
# WebSocket gap; the live feed and the 7-day backfill own the dynamic universe.
CATCH_UP_BATCH = 8
CATCH_UP_SECONDS = 5.0
# A stale WebSocket must never freeze exits. REST tickers are refreshed by the
# sweep; the L2 book is dropped for open positions so the position manager uses
# those REST quotes instead of a frozen book.
FEED_STALE_SECONDS = 30.0
DISPATCH_RETRY_VENUE = 300.0
DISPATCH_RETRY_DYNAMIC = 1800.0


def _utc(value: dt.datetime, field: str) -> dt.datetime:
    if not isinstance(value, dt.datetime):
        raise ValueError("{0} must be a datetime".format(field))
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _iso(value: dt.datetime) -> str:
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _aligned(stamp: str) -> bool:
    """True only for a timestamp on a five-minute boundary."""
    try:
        text = stamp[:-1] + "+00:00" if stamp.endswith("Z") else stamp
        value = dt.datetime.fromisoformat(text)
        return (value.minute % 5 == 0 and value.second == 0
                and value.microsecond == 0)
    except (TypeError, ValueError):
        return False


def _price(micro_usdt: int) -> str:
    value = (Decimal(micro_usdt) / Decimal(1_000_000)).quantize(
        Decimal("0.000001"))
    return format(value.normalize(), "f")


def _r_text(value: object) -> str:
    """Two-decimal signed R-multiple for telemetry, exact Decimal only."""
    if value is None:
        return "—"
    try:
        rounded = Decimal(value).quantize(Decimal("0.01"),
                                          rounding=ROUND_HALF_UP)
    except Exception:
        return "—"
    if rounded > 0:
        return "+{0}".format(rounded)
    return format(rounded, "f")


def _cap_text(micro: object) -> Optional[str]:
    text = web.format_micro_usdt(micro)
    if text is None:
        return None
    return text if "." in text else text + ".0"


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
            if not _aligned(row[0]):
                continue
            self._bars.append(regimes.Bar(
                candle_open_at=row[0], open=Decimal(row[1]),
                high=Decimal(row[2]), low=Decimal(row[3]),
                close=Decimal(row[4]), volume=Decimal(row[5])))
        return len(self._bars)

    def add(self, candle: delta_client.Candle) -> bool:
        with self._lock:
            return self._add_locked(candle)

    def backfill(self, candles: Sequence[delta_client.Candle]) -> int:
        """Insert public history without the live-ring ordering guard, then reload."""
        with self._lock:
            for candle in sorted(candles, key=lambda item: item.candle_open_at):
                if candle.bar_seconds != 300:
                    continue
                if not _aligned(candle.candle_open_at):
                    continue
                self._insert_locked(candle)
            return self._hydrate_locked()

    def _insert_locked(self, candle: delta_client.Candle) -> bool:
        exchange = getattr(candle, "exchange", None) or venues.exchange_for(
            candle.instrument_symbol)
        underlying = venues.underlying_for(candle.instrument_symbol)
        if underlying is None:
            underlying = (_PERP_UNDERLYING_BY_SYMBOL.get(candle.instrument_symbol)
                          or _SPOT_UNDERLYING_BY_SYMBOL.get(
                              candle.instrument_symbol))
        if underlying:
            underlying = universe.register_asset(underlying, "candle") or underlying
        if universe.normalize_underlying(underlying) is None:
            return False
        try:
            cursor = self.conn.execute(
                "INSERT OR IGNORE INTO market_candles"
                " (instrument_symbol, exchange, underlying, candle_open_at,"
                " open_micro_usdt, high_micro_usdt, low_micro_usdt,"
                " close_micro_usdt, volume_micro_usdt, bar_seconds)"
                " VALUES (?,?,?,?,?,?,?,?,?,?)",
                (self.instrument_symbol, exchange, underlying,
                 candle.candle_open_at, candle.open_micro_usdt,
                 candle.high_micro_usdt, candle.low_micro_usdt,
                 candle.close_micro_usdt, candle.volume_micro_usdt, 300))
        except sqlite3.IntegrityError:
            return False
        return cursor.rowcount > 0

    def _add_locked(self, candle: delta_client.Candle) -> bool:
        if candle.bar_seconds != 300:
            return False
        if not _aligned(candle.candle_open_at):
            return False
        if self._bars and candle.candle_open_at <= self._bars[-1].candle_open_at:
            return False
        if not self._insert_locked(candle):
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
                 client: Optional[delta_client.DeltaPublicClient] = None,
                 clients: Optional[Mapping[str, Any]] = None,
                 primary_symbol: str = "BTCUSD",
                 clock: Optional[Callable[[], dt.datetime]] = None,
                 universe_limit: int = 80,
                 discovery_refresh_seconds: int = 300) -> None:
        self.conn = conn
        self.symbols = tuple(symbols)
        if primary_symbol not in self.symbols:
            raise ValueError("primary_symbol must be one of symbols")
        self.primary_symbol = primary_symbol
        self._primary_underlying = primary_symbol[:-3]
        self.sentinel_config = sentinel_config
        self.matcher_config = matcher_config
        self.rings: Dict[str, CandleRing] = {}
        self.tickers: Dict[str, delta_client.Ticker] = {}
        self.order_books: Dict[str, matcher.OrderBook] = {}
        self.current_regime: Optional[regimes.RegimeEvaluation] = None
        self.market_views: Dict[str, Optional[signals.MarketView]] = {}
        self.assessments: Dict[str, intelligence.DirectionalAssessment] = {}
        self.regimes_by_underlying: Dict[str, regimes.RegimeEvaluation] = {}
        self.last_pipeline_result: Optional[pipeline.PipelineRunResult] = None
        self.instrument_matrix: Dict[str, object] = {}
        self.resources = web.ResourceRegistry()
        self._feed_factory = feed_factory or self._default_feed
        self._client = client
        self._clients: Dict[str, Any] = dict(clients or {})
        if client is not None:
            self._clients[venues.DELTA] = client
        self._feed_symbols: List[str] = self._delta_symbols()
        self._option_symbols: List[str] = []
        self._inr_symbols: List[str] = []
        self._feed_channel_symbols_cache: Dict[str, List[str]] = {}
        self._feed_scope_key: Tuple[Tuple[str, Tuple[str, ...]], ...] = ()
        self._pipeline = proposal_pipeline
        self._oracle_provider = oracle_provider
        self._portfolio_provider = portfolio_provider or self._default_portfolio
        self._directions = dict(directions or {})
        self._on_update = on_update
        self._db_lock = db_lock or threading.RLock()
        self.log = logbook.LogBook(
            conn, self._db_lock, throttle_seconds=60.0)
        self._last_regime: Dict[str, Optional[str]] = {}
        self._last_diagnostics: Dict[str, regimes.RegimeDiagnostic] = {}
        self._last_cycle_bar: Optional[str] = None
        self._dispatched_bars: Dict[str, str] = {}
        self._universe_limit = max(4, int(universe_limit))
        self._discovery_refresh_seconds = max(60, int(discovery_refresh_seconds))
        self._last_discovery_at: Optional[dt.datetime] = None
        self._exchange_down_until: Dict[str, float] = {}
        self._dispatch_blocked: Dict[str, float] = {}
        self._hydration_failures: Dict[str, int] = {}
        self._hydration_blocked: Dict[str, float] = {}
        self._universe_symbols: List[str] = []
        self._catch_up_cursor = 0
        self._last_event_at = 0.0
        if self._pipeline is None:
            self._pipeline = pipeline.ForwardExecutionPipeline(
                conn, sentinel_config, matcher_config,
                tickers=self.tickers, directions=self._directions,
                portfolio_provider=self._portfolio_provider,
                oracle_provider=self._oracle_for_underlying,
                direct_config=direct.DirectConfig(allow_partial=True))
        self._clock = clock or (lambda: dt.datetime.now(UTC))
        self._power = state.Power.POWER_OFF
        self._running = False
        self._dispatch_enabled = False
        self._feed = None
        self._feed_thread: Optional[threading.Thread] = None
        self._sweep_thread: Optional[threading.Thread] = None
        self._sweep_stop = threading.Event()
        # Telemetry is observational only: counters and a bounded event log.
        # Nothing here participates in matching, risk or database writes.
        self._telemetry_lock = threading.Lock()
        self._event_seq = 0
        self._events: Deque[Dict[str, object]] = deque(maxlen=EVENT_LIMIT)
        self._feed_status = "OFFLINE"
        self._pulse = 0
        self._io_seq = 0
        self._last_latency_ms: Optional[int] = None
        self._last_scan_at: Optional[dt.datetime] = None
        self._scanning = False

    def _client_for(self, symbol: str):
        exchange = venues.exchange_for(symbol)
        client = self._clients.get(exchange)
        if client is None and exchange == venues.DELTA:
            client = self._client
        return client

    def _delta_symbols(self) -> List[str]:
        return [symbol for symbol in self.symbols
                if venues.exchange_for(symbol) == venues.DELTA]

    def _default_feed(self, on_event: Callable[[Any], None]):
        scopes = self._feed_channel_symbols()
        self._feed_symbols = scopes["v2/ticker"]
        return delta_client.DeltaWebSocketFeed(
            list(CHANNELS), self._feed_symbols, on_event=on_event,
            channel_symbols=scopes)

    def _open_position_symbols(self) -> set:
        try:
            with self._db_lock:
                return {row[0] for row in self.conn.execute(
                    "SELECT DISTINCT instrument_symbol FROM positions"
                    " WHERE status <> 'CLOSED'")}
        except sqlite3.Error:
            return set()

    def _feed_is_stale(self) -> bool:
        if self._last_event_at <= 0:
            return True
        return (time.monotonic() - self._last_event_at) > FEED_STALE_SECONDS

    def _drop_stale_open_books(self) -> int:
        """Force open positions onto REST tickers while the WS is stale."""
        dropped = 0
        for symbol in self._open_position_symbols():
            if self.order_books.pop(symbol, None) is not None:
                dropped += 1
        return dropped

    def _feed_channel_symbols(self) -> Dict[str, List[str]]:
        """Scope each public channel to what it actually needs.

        Ticker and closed-bar candles stay broad so the scanner keeps its
        universe. L2 stays on held/core risk only: the primary underlyings,
        every open position and native INR pairs. Candidate entries use the
        existing ticker quote fallback (best bid/ask plus size), so option and
        dynamic-perp depth subscriptions are not paid for before a position
        exists.
        """
        delta = set(self._delta_symbols())
        # Core symbols are unconditional: a discovery gap must never leave the
        # public feed empty and fail the boot.
        delta.update(universe.PERPETUAL_SYMBOLS.values())
        delta.update(venues.DELTA_SPOT_WATCHLIST)
        options = set(self._option_symbols)
        inr = set(self._inr_symbols)
        open_symbols = {
            symbol for symbol in self._open_position_symbols()
            if venues.exchange_for(symbol) == venues.DELTA}
        primary = {symbol for symbol in universe.PERPETUAL_SYMBOLS.values()
                   if symbol in delta}
        ticker = sorted(delta | options | inr | open_symbols)
        l2 = sorted(primary | inr | open_symbols)
        candles = sorted(delta)
        scopes = {
            "v2/ticker": ticker,
            "l2_updates": l2,
            "candlestick_5m": candles,
        }
        self._feed_channel_symbols_cache = scopes
        self._feed_scope_key = tuple(
            (channel, tuple(scopes[channel])) for channel in sorted(scopes))
        return scopes

    def _default_oracle(self) -> Optional[sentinel.OracleState]:
        return bootstrap.build_oracle(
            self.tickers, self._primary_underlying, self._clock())

    def _refresh_symbol_ticker(self, symbol: str) -> None:
        client = self._client_for(symbol)
        if client is None:
            return
        ticker = self.tickers.get(symbol)
        stale = ticker is None
        if ticker is not None:
            try:
                stamped = _utc(dt.datetime.fromisoformat(
                    ticker.timestamp.replace("Z", "+00:00")), "timestamp")
                stale = (_utc(self._clock(), "clock") - stamped).total_seconds() > 3
            except (TypeError, ValueError):
                stale = True
        if not stale:
            return
        try:
            self._inc_io()
            self.tickers[symbol] = client.fetch_ticker(
                venues.venue_symbol(symbol))
        except Exception:
            self._mark_api_failure(venues.exchange_for(symbol))

    def _oracle_for_underlying(self, underlying: str,
                               exchange: str = venues.DELTA
                               ) -> Optional[sentinel.OracleState]:
        if self._oracle_provider is not None:
            try:
                return self._oracle_provider(underlying, exchange)
            except TypeError:
                try:
                    return self._oracle_provider(underlying)
                except TypeError:
                    try:
                        return self._oracle_provider()
                    except Exception:
                        return None
                except Exception:
                    return None
            except Exception:
                return None
        if exchange == venues.DELTA:
            delta_symbol = universe.perpetual_symbol(underlying)
            if delta_symbol:
                self._refresh_symbol_ticker(delta_symbol)
            return bootstrap.build_oracle(self.tickers, underlying, self._clock())
        symbol = None
        for candidate in self.symbols:
            if (venues.exchange_for(candidate) == exchange
                    and venues.underlying_for(candidate) == underlying):
                symbol = candidate
                break
        if symbol is None:
            return None
        self._refresh_symbol_ticker(symbol)
        ticker = self.tickers.get(symbol)
        if ticker is None or ticker.mark_price_micro_usdt <= 0 \
                or ticker.index_price_micro_usdt <= 0:
            return None
        try:
            stamped = _utc(dt.datetime.fromisoformat(
                ticker.timestamp.replace("Z", "+00:00")), "timestamp")
        except (TypeError, ValueError):
            return None
        age = Decimal(str(max(
            0.0, (_utc(self._clock(), "clock") - stamped).total_seconds())))
        return sentinel.OracleState(
            mark_price_micro_usdt=int(ticker.mark_price_micro_usdt),
            index_price_micro_usdt=int(ticker.index_price_micro_usdt),
            age_seconds=age)

    def _dispatch_retry_window(self, underlying: str, exchange: str) -> float:
        """Seconds before an unoracled symbol is attempted again."""
        if underlying in universe.PERPETUAL_UNDERLYINGS:
            return DISPATCH_RETRY_PRIMARY
        if exchange == venues.DELTA and universe.perpetual_symbol(
                underlying) is None:
            # Delta lists many dynamic perps, but the frozen oracle register
            # only admits BTC/ETH/SOL/XRP. These symbols cannot resolve an
            # oracle without an owner amendment, so park them quietly.
            return DISPATCH_RETRY_DYNAMIC
        return DISPATCH_RETRY_VENUE

    def _default_portfolio(self) -> Optional[sentinel.PortfolioState]:
        return bootstrap.build_portfolio(self.conn, self.tickers, self._clock())

    @property
    def worker_count(self) -> int:
        return len(self.resources)

    def _inc_io(self) -> None:
        with self._telemetry_lock:
            self._io_seq += 1

    def _set_feed_status(self, status: str) -> None:
        with self._telemetry_lock:
            self._feed_status = status

    def _emit_event(self, kind: str, accent: str, message: str) -> None:
        """Append one observational event. Never writes to SQLite."""
        with self._telemetry_lock:
            self._event_seq += 1
            self._events.append({
                "id": self._event_seq,
                "at": _iso(self._clock()),
                "kind": kind,
                "accent": accent,
                "message": message,
            })

    def _note_feed_event(self, event: Any) -> None:
        """Count one processed public event and record genuine feed latency."""
        self._last_event_at = time.monotonic()
        age_ms: Optional[int] = None
        stamp = getattr(event, "timestamp", None)
        if isinstance(stamp, str) and stamp:
            try:
                parsed = dt.datetime.fromisoformat(stamp.replace("Z", "+00:00"))
                if parsed.tzinfo is None:
                    parsed = parsed.replace(tzinfo=UTC)
                age = (self._clock() - parsed.astimezone(UTC)).total_seconds()
                age_ms = max(0, int(round(age * 1000)))
            except (TypeError, ValueError):
                age_ms = None
        with self._telemetry_lock:
            self._pulse += 1
            self._io_seq += 1
            self._feed_status = "CONNECTED"
            if age_ms is not None:
                self._last_latency_ms = age_ms

    def telemetry_snapshot(self) -> Dict[str, object]:
        """Read-only live state for the dashboard status bar."""
        now = _utc(self._clock(), "clock")
        with self._telemetry_lock:
            running = self._running
            feed_status = self._feed_status
            pulse = self._pulse
            io_seq = self._io_seq
            latency_ms = self._last_latency_ms
            scan_at = self._last_scan_at
            scanning = self._scanning
            events = list(self._events)
        if not running:
            feed_status = "OFFLINE"
            latency_ms = None
        elif feed_status != "CONNECTED":
            feed_status = "RECONNECTING"
        with self._db_lock:
            power = self._power
            row = self.conn.execute(
                "SELECT balance_micro_usdt FROM account_balances"
                " WHERE account_id = ? AND currency = ?",
                (bootstrap.PAPER_ACCOUNT_ID,
                 bootstrap.SETTLEMENT_CURRENCY)).fetchone()
            balance = (int(row[0]) if row is not None and row[0] is not None
                       else None)
            try:
                wallet_rows = self.conn.execute(
                    "SELECT COUNT(*) FROM wallet_balances").fetchone()
                if wallet_rows is not None and int(wallet_rows[0]) > 0:
                    balance = wallet.cash_usdt_micro(
                        self.conn,
                        bootstrap.usdt_inr_reference_rate_paise(self.conn))
            except Exception as exc:
                self.log.exception(
                    "telemetry", "wallet cash balance read failed", exc)
            ring_counts = {
                symbol: (len(self.rings[symbol].bars())
                         if symbol in self.rings else 0)
                for symbol in self.symbols}
            # Warm-up is a health statement about the primary execution
            # underlyings, not about every dynamically discovered symbol that
            # may still be hydrating in the background.
            primary_symbols = [
                symbol for symbol in universe.PERPETUAL_SYMBOLS.values()
                if symbol in self.symbols]
            if not primary_symbols:
                primary_symbols = [self.primary_symbol]
            warmup = all(
                ring_counts.get(symbol, 0) >= regimes.WARMUP_BARS
                for symbol in primary_symbols)
            open_positions = int(self.conn.execute(
                "SELECT COUNT(DISTINCT trade_id) FROM positions"
                " WHERE status <> 'CLOSED'").fetchone()[0])
            daily_trades = pipeline.daily_trade_count(self.conn, now)
            net_vega = self._net_vega_locked()
            # Only the live classification is telemetry. Falling back to the
            # most recent CLASSIFIED row would show a stale regime whenever the
            # current bar is G7 / INSUFFICIENT_DATA.
            regime = self.current_regime
            regime_id = (regime.regime_id
                         if regime is not None else None)
            diagnostic = (regime.diagnostic.as_dict()
                          if regime is not None and regime.diagnostic else None)
            regime_code = (regime.diagnostic.code
                           if regime is not None and regime.diagnostic else None)
            underlyings = {}
            for symbol in self.symbols:
                exchange = venues.exchange_for(symbol)
                underlying = venues.underlying_for(symbol) or symbol
                key = "{0}:{1}".format(exchange, underlying)
                evaluation = self.regimes_by_underlying.get(key)
                assessment = self.assessments.get(key)
                underlyings[key] = {
                    "instrument_symbol": symbol,
                    "bars": ring_counts.get(symbol, 0),
                    "regime_id": (evaluation.regime_id
                                  if evaluation is not None else None),
                    "regime_name": (evaluation.regime_name
                                    if evaluation is not None else None),
                    "gate": (evaluation.gate_matched
                             if evaluation is not None else None),
                    "diagnostic": (evaluation.diagnostic.as_dict()
                                   if evaluation is not None
                                   and evaluation.diagnostic else None),
                    "assessment": (assessment.as_dict()
                                   if assessment is not None else None),
                }
            funnel_counts = funnel.snapshot(self.conn, now)
        evaluating = bool(
            scanning or (scan_at is not None
                         and (now - scan_at).total_seconds() < 2))
        return {
            "generated_at": _iso(now),
            "engine": {
                "power": power.value,
                "autotrader": ("RUNNING"
                               if power is state.Power.AUTOTRADER_RUNNING
                               else "STOPPED"),
                "paper_balance_micro_usdt": balance,
                "paper_balance_text": web.format_micro_usdt(balance),
            },
            "feed": {
                "status": feed_status,
                "pulse": pulse,
                "latency_ms": latency_ms,
                "io": io_seq,
                "subscriptions": {
                    "channels": {
                        channel: len(symbols)
                        for channel, symbols in
                        (self._feed_channel_symbols_cache or {}).items()},
                    "ticker_symbols": len(
                        (self._feed_channel_symbols_cache or {}).get(
                            "v2/ticker", [])),
                    "l2_symbols": len(
                        (self._feed_channel_symbols_cache or {}).get(
                            "l2_updates", [])),
                    "candle_symbols": len(
                        (self._feed_channel_symbols_cache or {}).get(
                            "candlestick_5m", [])),
                },
            },
            "ring": {
                "btc_bars": ring_counts.get("BTCUSD", 0),
                "eth_bars": ring_counts.get("ETHUSD", 0),
                "sol_bars": ring_counts.get("SOLUSD", 0),
                "xrp_bars": ring_counts.get("XRPUSD", 0),
                "capacity": regimes.MAX_BARS,
                "warmup": "SATISFIED" if warmup else "PENDING",
            },
            "scan": {
                "state": "EVALUATING" if evaluating else "IDLE",
                "seconds_left": (-int(now.timestamp())) % regimes.BAR_SECONDS,
                "regime_id": regime_id,
                "regime_status": (regimes.CLASSIFIED if regime_id
                                  else regimes.INSUFFICIENT)
                if regime is not None else None,
                "regime_code": regime_code,
                "diagnostic": diagnostic,
                "underlyings": underlyings,
            },
            "caps": {
                "open_positions": open_positions,
                "open_positions_limit": self.sentinel_config.max_positions,
                "daily_trades": daily_trades,
                "daily_limit": pipeline.DAILY_CEILING,
                "daily_day": funnel.ist_day(now),
                "daily_timezone": IST_LABEL,
                "net_vega_micro_usdt": net_vega,
                "net_vega_text": web.format_micro_usdt(net_vega),
                "vega_cap_text": _cap_text(
                    self.sentinel_config.vega_cap_micro_usdt),
            },
            "funnel": funnel_counts,
            "capabilities": self.instrument_matrix,
            "events": events,
        }

    def _net_vega_locked(self) -> Optional[int]:
        """Signed vega across open parents, or ``None`` when vega is absent."""
        rows = self.conn.execute(
            "SELECT instrument_symbol, quantity, metadata_json, instrument_type,"
            " contract_multiplier FROM positions WHERE status <> 'CLOSED'").fetchall()
        tickers = dict(self.tickers)
        total = 0
        for row in rows:
            if str(row[3] or "") not in ("CALL", "PUT"):
                continue
            try:
                metadata = json.loads(row[2] or "{}")
            except (TypeError, ValueError):
                return None
            side = metadata.get("side")
            if side not in ("BUY", "SELL"):
                return None
            ticker = tickers.get(row[0])
            if ticker is None or ticker.vega_micro_usdt is None:
                return None
            sign = 1 if side == "BUY" else -1
            multiplier = int(row[4] or 0)
            if multiplier <= 0:
                return None
            total += int(
                sign * int(ticker.vega_micro_usdt) * int(row[1])
                * multiplier / 100_000_000)
        return total

    def _start_workers(self) -> None:
        if self._feed_thread is not None or self._sweep_thread is not None:
            return
        self._running = True
        self.tickers.clear()
        self.order_books.clear()
        with self._telemetry_lock:
            self._feed_status = "RECONNECTING"
            self._pulse = 0
            self._io_seq = 0
            self._last_latency_ms = None
            self._last_scan_at = None
        self._sync_instruments()
        self._last_discovery_at = _utc(self._clock(), "clock")
        for symbol in self.symbols:
            self.rings.setdefault(
                symbol, CandleRing(self.conn, symbol, lock=self._db_lock)).hydrate()
        self._backfill_candles()
        for symbol in self.symbols:
            ring = self.rings.get(symbol)
            if ring is None or not ring.bars():
                continue
            evaluation = regimes.evaluate_regime(
                ring.bars(), continuity=True)
            self._record_regime(symbol, ring, evaluation)
            exchange = venues.exchange_for(symbol)
            underlying = venues.underlying_for(symbol) or symbol
            key = "{0}:{1}".format(exchange, underlying)
            self.regimes_by_underlying[key] = evaluation
            try:
                assessment = intelligence.assess(
                    ring.bars(), symbol, underlying)
                self.assessments[key] = assessment
                if self._persist_assessment(assessment):
                    self._count_assessment(assessment)
            except Exception as exc:
                self.log.exception(
                    "intelligence", "directional assessment failed", exc,
                    {"symbol": symbol})
            if symbol == self.primary_symbol:
                self.current_regime = evaluation
        self._notify()
        if self.symbols:
            self._feed = self._feed_factory(self.handle_event)
            self._feed_thread = threading.Thread(
                target=self._feed_loop, daemon=True, name="sandwich-feed")
            self.resources.register("feed", self._stop_feed)
            self._feed_thread.start()
        self._sweep_stop = threading.Event()
        self._sweep_thread = threading.Thread(
            target=self._sweep_loop, daemon=True, name="sandwich-sweeper")
        self.resources.register("sweeper", self._sweep_stop.set)
        self._sweep_thread.start()

    def _backfill_candles(self) -> None:
        """Fill the warm-up window once; the live feed owns increments after.

        The window is exactly seven calendar days (168 hours), hard-capped by
        the 2,016-bar ring. The fetch is public and read-only; a failure leaves
        the ring below 160 and the classifier in ``INSUFFICIENT_DATA``.
        """
        if not self._clients and self._client is None:
            return
        end = int(_utc(self._clock(), "clock").timestamp())
        start = end - 7 * 24 * 3600
        before = {
            symbol: len(self.rings[symbol].bars())
            if symbol in self.rings else 0
            for symbol in self.symbols}
        # A bounded batch keeps one sweep from hammering public REST when a
        # newly listed symbol has no history. Symbols that fail twice are
        # parked for their venue's retry window instead of retrying every 30s.
        fetches = 0
        for symbol in self.symbols:
            if fetches >= HYDRATION_BATCH:
                break
            ring = self.rings.get(symbol)
            if ring is None or len(ring.bars()) >= regimes.MAX_BARS:
                continue
            if time.monotonic() < self._hydration_blocked.get(symbol, 0.0):
                continue
            client = self._client_for(symbol)
            if client is None:
                continue
            fetches += 1
            try:
                self._inc_io()
                candles = client.fetch_candles(
                    venues.venue_symbol(symbol), start, end)
            except Exception as exc:
                self._note_hydration_failure(symbol, type(exc).__name__)
                continue
            ring.backfill(candles)
            if len(ring.bars()) < regimes.WARMUP_BARS:
                self._note_hydration_failure(
                    symbol, "insufficient_bars:{0}".format(len(ring.bars())))
            else:
                self._hydration_failures.pop(symbol, None)
                self._hydration_blocked.pop(symbol, None)
        if not self.symbols:
            return
        complete = all(
            symbol in self.rings
            and len(self.rings[symbol].bars()) >= regimes.WARMUP_BARS
            for symbol in self.symbols)
        already = all(before.get(symbol, 0) >= regimes.WARMUP_BARS
                      for symbol in self.symbols)
        if complete and not already:
            total = sum(len(self.rings[symbol].bars())
                        for symbol in self.symbols)
            names = "/".join(
                symbol[:-3] if symbol.endswith("USD") else symbol
                for symbol in self.symbols)
            self._emit_event(
                "hydration", "cyan",
                "Public Hydration: {0} five-minute bars ingested for {1}".format(
                    total, names))

    def _note_hydration_failure(self, symbol: str, detail: str) -> None:
        """Log once per failure streak, then park with venue-aware backoff."""
        failures = self._hydration_failures.get(symbol, 0)
        self._hydration_failures[symbol] = failures + 1
        if failures == 0:
            self.log.warning(
                "hydration",
                "public candle hydration incomplete for {0}".format(symbol),
                {"symbol": symbol, "detail": detail})
            self._emit_event(
                "hydration", "amber",
                "Hydration Warning: Public REST retry scheduled ({0})".format(
                    detail))
        if failures + 1 >= 2:
            exchange = venues.exchange_for(symbol)
            underlying = venues.underlying_for(symbol) or symbol
            self._hydration_blocked[symbol] = (
                time.monotonic() + self._dispatch_retry_window(
                    underlying, exchange))
            # Next window gets one fresh attempt and one fresh warning.
            self._hydration_failures[symbol] = 1

    def _sync_instruments(self) -> None:
        """Discover every configured venue and persist the multi-venue matrix."""
        clients = dict(self._clients)
        if self._client is not None:
            clients.setdefault(venues.DELTA, self._client)
        if not clients:
            return
        now = _utc(self._clock(), "clock")
        products_all: List[Any] = []
        tickers_all: List[Any] = []
        adapter_rejections: List[Dict[str, Any]] = []
        failed: Dict[str, str] = {}
        succeeded: List[str] = []
        for exchange, client in clients.items():
            if not self._exchange_available(exchange):
                continue
            try:
                self._inc_io()
                products = client.fetch_products()
                if not products:
                    raise ValueError("venue returned no products")
                self._inc_io()
                tickers = client.fetch_tickers()
            except Exception as exc:
                detail = "{0}: {1}".format(
                    type(exc).__name__, str(exc)[:160])
                failed[exchange] = detail
                self.log.exception(
                    "discovery", "venue discovery failed", exc,
                    {"exchange": exchange})
                self._mark_api_failure(exchange)
                self._mark_exchange_health(exchange, False, detail)
                continue
            succeeded.append(exchange)
            self._mark_api_success(exchange)
            self._mark_exchange_health(exchange, True, "", len(products))
            adapter_rejections.extend(getattr(client, "rejections", []) or [])
            products_all.extend(products)
            tickers_all.extend(tickers)
            for spec in products:
                asset = universe.register_asset(spec.underlying, exchange)
                if asset:
                    self._upsert_asset(asset, exchange, now)
        if not products_all:
            return
        self.tickers.update({ticker.symbol: ticker for ticker in tickers_all})
        self.instrument_matrix = venue.capability_matrix(products_all, now)
        # Reference index for Delta option ATM selection.
        spot: Dict[str, int] = {}
        for ticker in tickers_all:
            if venues.exchange_for(ticker.symbol) != venues.DELTA:
                continue
            if ticker.symbol in set(universe.PERPETUAL_SYMBOLS.values()) \
                    and ticker.index_price_micro_usdt > 0:
                underlying = venues.underlying_for(ticker.symbol)
                if underlying:
                    spot[underlying] = ticker.index_price_micro_usdt
        # Enrich futures open interest for symbols the engine actually watches.
        for symbol in self.symbols:
            client = self._client_for(symbol)
            exchange = venues.exchange_for(symbol)
            if exchange != venues.BINANCE_FUTURES or client is None:
                continue
            ticker = self.tickers.get(symbol)
            if ticker is None:
                continue
            try:
                units = client.fetch_open_interest(symbol)
            except Exception as exc:
                self.log.exception(
                    "discovery", "open interest refresh failed", exc,
                    {"symbol": symbol})
                continue
            oi = (units * int(ticker.mark_price_micro_usdt)) // 100_000_000
            import dataclasses
            self.tickers[symbol] = dataclasses.replace(
                ticker, open_interest_micro_usdt=oi)

        options = []
        for spec in products_all:
            if spec.instrument_type not in ("CALL", "PUT"):
                continue
            if venues.exchange_for(spec.symbol) != venues.DELTA:
                continue
            if universe.normalize_underlying(spec.underlying) not in \
                    universe.OPTION_UNDERLYING_SET:
                continue
            if not spec.expiry_at or not spec.strike_price_micro_usdt:
                continue
            try:
                expiry = _utc(dt.datetime.fromisoformat(
                    spec.expiry_at.replace("Z", "+00:00")), "expiry_at")
            except (TypeError, ValueError):
                continue
            if expiry <= now:
                continue
            options.append((expiry, spec))
        grouped: Dict[str, List[Tuple[dt.datetime, Any]]] = {}
        for expiry, spec in options:
            grouped.setdefault(spec.underlying, []).append((expiry, spec))
        selected: List[str] = []
        for underlying, items in grouped.items():
            expiry = min(item[0] for item in items)
            rows = [spec for item_expiry, spec in items if item_expiry == expiry]
            strikes = sorted({spec.strike_price_micro_usdt for spec in rows})
            if not strikes:
                continue
            reference = spot.get(underlying) or strikes[len(strikes) // 2]
            atm = min(range(len(strikes)),
                      key=lambda index: abs(strikes[index] - reference))
            window = set(strikes[max(0, atm - 5):atm + 6])
            selected.extend(spec.symbol for spec in rows
                            if spec.strike_price_micro_usdt in window)
        self._option_symbols = sorted(set(selected))
        persisted_by_exchange: Dict[str, int] = {}
        rejected_by_exchange: Dict[str, int] = {}
        rejection_rows: List[Tuple[str, str, str, str]] = []
        for item in adapter_rejections:
            exchange_name = str(item.get("exchange") or "UNKNOWN")
            rejected_by_exchange[exchange_name] = (
                rejected_by_exchange.get(exchange_name, 0) + 1)
            rejection_rows.append((
                exchange_name, str(item.get("symbol") or ""),
                str(item.get("reason") or "ADAPTER_REJECTION"),
                "quote={0}".format(item.get("quote_currency") or "")))
        try:
            with self._db_lock:
                self.conn.execute("BEGIN IMMEDIATE")
                # Only a venue that answered may retire its own rows. A
                # failed fetch must not deactivate that venue's instruments,
                # or one outage empties the feed and the dynamic universe.
                if succeeded:
                    placeholders = ",".join("?" for _ in succeeded)
                    self.conn.execute(
                        "UPDATE instruments SET is_active = 0"
                        " WHERE exchange IN ({0})".format(placeholders),
                        tuple(succeeded))
                for spec in products_all:
                    underlying = universe.normalize_underlying(spec.underlying)
                    exchange_name = str(spec.exchange or venues.DELTA)
                    reason = None
                    if underlying is None:
                        reason = "UNREGISTERED_UNDERLYING"
                    elif spec.tick_size_micro_usdt <= 0:
                        reason = "INVALID_TICK_SIZE"
                    elif spec.lot_size <= 0 or spec.min_order_size < 0:
                        reason = "INVALID_LOT_SIZE"
                    elif spec.settlement_currency not in ("USDT", "USD", "INR"):
                        reason = "UNSUPPORTED_SETTLEMENT_CURRENCY"
                    elif spec.instrument_type not in (
                            "CALL", "PUT", "PERP", "FUTURE", "SPOT"):
                        reason = "UNSUPPORTED_INSTRUMENT_TYPE"
                    if reason is not None:
                        rejected_by_exchange[exchange_name] = (
                            rejected_by_exchange.get(exchange_name, 0) + 1)
                        rejection_rows.append((
                            exchange_name, spec.symbol, reason,
                            "tick={0} lot={1} min={2} settle={3} quote={4}".format(
                                spec.tick_size_micro_usdt, spec.lot_size,
                                spec.min_order_size, spec.settlement_currency,
                                spec.quote_currency)))
                        continue
                    min_units = max(1, int(spec.min_order_size * 100_000_000))
                    self.conn.execute("SAVEPOINT instrument_row")
                    try:
                        self.conn.execute(
                            "INSERT INTO instruments (instrument_symbol, exchange,"
                            " underlying, instrument_type, settlement_currency,"
                            " quote_currency, base_currency, tick_size_micro_usdt,"
                            " strike_price_micro_usdt, lot_size,"
                            " min_order_size_units, quantity_precision,"
                            " contract_multiplier, expiry_at, trading_status,"
                            " paper_eligible, live_eligible, data_quality,"
                            " is_active, synced_at, last_verified_at)"
                            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,1,?,?)"
                            " ON CONFLICT(instrument_symbol) DO UPDATE SET"
                            " exchange=excluded.exchange,"
                            " underlying=excluded.underlying,"
                            " instrument_type=excluded.instrument_type,"
                            " settlement_currency=excluded.settlement_currency,"
                            " quote_currency=excluded.quote_currency,"
                            " base_currency=excluded.base_currency,"
                            " tick_size_micro_usdt=excluded.tick_size_micro_usdt,"
                            " strike_price_micro_usdt=excluded.strike_price_micro_usdt,"
                            " lot_size=excluded.lot_size,"
                            " min_order_size_units=excluded.min_order_size_units,"
                            " quantity_precision=excluded.quantity_precision,"
                            " contract_multiplier=excluded.contract_multiplier,"
                            " expiry_at=excluded.expiry_at,"
                            " trading_status=excluded.trading_status,"
                            " paper_eligible=excluded.paper_eligible,"
                            " live_eligible=excluded.live_eligible,"
                            " data_quality=excluded.data_quality, is_active=1,"
                            " synced_at=excluded.synced_at,"
                            " last_verified_at=excluded.last_verified_at",
                            (spec.symbol, exchange_name, underlying,
                             spec.instrument_type, spec.settlement_currency,
                             spec.quote_currency,
                             spec.base_currency or underlying,
                             spec.tick_size_micro_usdt,
                             spec.strike_price_micro_usdt, spec.lot_size,
                             min_units, spec.quantity_precision,
                             int(spec.contract_multiplier * 100_000_000),
                             spec.expiry_at, spec.trading_status,
                             1 if spec.trading_status == "operational" else 0,
                             0, spec.data_quality, _iso(now), _iso(now)))
                        self.conn.execute("RELEASE instrument_row")
                        persisted_by_exchange[exchange_name] = (
                            persisted_by_exchange.get(exchange_name, 0) + 1)
                    except sqlite3.Error as exc:
                        self.conn.execute("ROLLBACK TO instrument_row")
                        self.conn.execute("RELEASE instrument_row")
                        rejected_by_exchange[exchange_name] = (
                            rejected_by_exchange.get(exchange_name, 0) + 1)
                        rejection_rows.append((
                            exchange_name, spec.symbol,
                            "PERSISTENCE_ERROR", str(exc)[:180]))
                for exchange_name, symbol, reason, detail in rejection_rows:
                    try:
                        self.conn.execute(
                            "INSERT INTO instrument_rejections"
                            " (exchange, instrument_symbol, reason, detail)"
                            " SELECT ?,?,?,? WHERE NOT EXISTS ("
                            "  SELECT 1 FROM instrument_rejections"
                            "  WHERE exchange=? AND instrument_symbol=?"
                            "  AND reason=?)",
                            (exchange_name, symbol, reason, detail,
                             exchange_name, symbol, reason))
                    except sqlite3.Error as exc:
                        self.log.exception(
                            "discovery", "instrument rejection write failed",
                            exc, {"symbol": symbol})
                for row in self.instrument_matrix.get("rows", []):
                    if not isinstance(row, dict) or not row.get("symbols"):
                        continue
                    for symbol in row.get("symbols") or ():
                        exchange_name = venues.exchange_for(symbol)
                        self.conn.execute("SAVEPOINT capability_row")
                        try:
                            self.conn.execute(
                                "INSERT INTO instrument_capabilities"
                                " (instrument_symbol, instrument_class,"
                                " exchange, underlying, quote_currency, status,"
                                " liquidity_verified, note, captured_at)"
                                " VALUES (?,?,?,?,?,?,?,?,?)"
                                " ON CONFLICT(instrument_symbol) DO UPDATE SET"
                                " instrument_class=excluded.instrument_class,"
                                " exchange=excluded.exchange,"
                                " underlying=excluded.underlying,"
                                " quote_currency=excluded.quote_currency,"
                                " status=excluded.status,"
                                " liquidity_verified=excluded.liquidity_verified,"
                                " note=excluded.note,"
                                " captured_at=excluded.captured_at",
                                (symbol, row.get("instrument_class"),
                                 exchange_name, row.get("underlying"),
                                 "INR" if (row.get("instrument_class") == "SPOT"
                                           and exchange_name == venues.DELTA)
                                 else "USDT",
                                 str(row.get("status")), 0,
                                 str(row.get("note") or ""), _iso(now)))
                            self.conn.execute("RELEASE capability_row")
                        except sqlite3.Error as exc:
                            self.conn.execute("ROLLBACK TO capability_row")
                            self.conn.execute("RELEASE capability_row")
                            self.log.exception(
                                "discovery", "capability row write failed", exc,
                                {"symbol": symbol})
                for exchange_name in clients:
                    discovered = len([spec for spec in products_all
                                      if str(spec.exchange or venues.DELTA)
                                      == exchange_name]) + len([
                        item for item in adapter_rejections
                        if str(item.get("exchange") or "UNKNOWN")
                        == exchange_name])
                    self.conn.execute(
                        "INSERT INTO discovery_runs (exchange, discovered,"
                        " persisted, rejected, finished_at)"
                        " VALUES (?,?,?,?,?)",
                        (exchange_name, discovered,
                         persisted_by_exchange.get(exchange_name, 0),
                         rejected_by_exchange.get(exchange_name, 0),
                         _iso(now)))
                self.conn.execute("COMMIT")
        except sqlite3.Error as exc:
            if self.conn.in_transaction:
                self.conn.execute("ROLLBACK")
            self.log.exception(
                "discovery", "instrument persistence failed", exc)
            return
        for exchange_name in clients:
            if exchange_name in failed:
                # Keep the fetch error that was recorded above; overwriting it
                # with NO_PERSISTED_INSTRUMENTS hid a 21-hour Delta outage.
                continue
            count = persisted_by_exchange.get(exchange_name, 0)
            self._mark_exchange_health(
                exchange_name, count > 0,
                "" if count > 0 else "NO_PERSISTED_INSTRUMENTS", count)
        self._select_dynamic_universe()
        # Feed scoping is computed when the feed starts or restarts.

    def _select_dynamic_universe(self) -> List[str]:
        """Rank eligible instruments and choose the active evaluation set.

        Quotas keep venue and class coverage instead of letting one high-volume
        venue monopolise the watchlist. Open positions are always retained.
        """
        rows = self.conn.execute(
            "SELECT instrument_symbol, exchange, instrument_type, underlying"
            " FROM instruments WHERE is_active=1 AND paper_eligible=1"
            " AND trading_status='operational'").fetchall()
        option_symbols = {symbol for symbol, _exchange, instrument_type,
                          _underlying in rows
                          if instrument_type in ("CALL", "PUT")}
        open_symbols = {row[0] for row in self.conn.execute(
            "SELECT DISTINCT instrument_symbol FROM positions"
            " WHERE status <> 'CLOSED'")} - option_symbols
        scored: Dict[str, List[Tuple[int, str]]] = {}
        for symbol, exchange, instrument_type, underlying in rows:
            if instrument_type in ("CALL", "PUT"):
                continue  # options are resolved around the underlying view
            ticker = self.tickers.get(symbol)
            if ticker is None:
                continue
            turnover = int(ticker.turnover_24h_micro_usdt or 0)
            oi = int(ticker.open_interest_micro_usdt or 0)
            bid = ticker.best_bid_micro_usdt
            ask = ticker.best_ask_micro_usdt
            index = ticker.index_price_micro_usdt or 1
            spread_bps = (((ask - bid) * 10_000) // index
                          if bid and ask and ask > bid else 10_000)
            score = (turnover // 1_000_000) + (oi // 1_000_000) \
                - spread_bps * 1_000
            scored.setdefault((str(exchange), str(instrument_type)), []).append(
                (score, symbol))
        quotas = {
            (venues.DELTA, "PERP"): 16,
            (venues.DELTA, "SPOT"): 4,
            (venues.BINANCE_SPOT, "SPOT"): 24,
            (venues.BINANCE_FUTURES, "PERP"): 24,
            (venues.BINANCE_FUTURES, "FUTURE"): 8,
        }
        selected: List[str] = []
        for key, items in scored.items():
            items.sort(key=lambda item: (-item[0], item[1]))
            limit = quotas.get(key, 8)
            selected.extend(symbol for _score, symbol in items[:limit])
        # Always retain the primary market and open positions.
        if self.primary_symbol not in selected and any(
                row[0] == self.primary_symbol for row in rows):
            selected.insert(0, self.primary_symbol)
        for symbol in sorted(open_symbols):
            if symbol not in selected and any(row[0] == symbol for row in rows):
                selected.insert(0, symbol)
        selected = list(dict.fromkeys(selected))[:self._universe_limit]
        self._universe_symbols = selected
        self.symbols = list(selected)
        try:
            self._inr_symbols = sorted(
                row[0] for row in self.conn.execute(
                    "SELECT instrument_symbol FROM instruments"
                    " WHERE exchange=? AND instrument_type='SPOT'"
                    " AND quote_currency='INR' AND is_active=1"
                    " AND paper_eligible=1", (venues.DELTA,)))
        except sqlite3.Error:
            self._inr_symbols = []
        return selected

    def _apply_dynamic_universe(self) -> None:
        """Add rings for new selections and retire symbols with no exposure."""
        selected = set(self._universe_symbols or self.symbols)
        # The frozen execution core must never disappear because a discovery
        # sweep could not score its ticker. Without this, an empty Delta
        # selection leaves the public feed with no symbols and auto-start dies.
        selected.update(universe.PERPETUAL_SYMBOLS.values())
        selected.update(venues.DELTA_SPOT_WATCHLIST)
        for symbol in selected:
            if symbol not in self.rings:
                self.rings[symbol] = CandleRing(
                    self.conn, symbol, lock=self._db_lock)
        option_symbols = {
            row[0] for row in self.conn.execute(
                "SELECT instrument_symbol FROM instruments"
                " WHERE instrument_type IN ('CALL','PUT')")}
        open_symbols = {row[0] for row in self.conn.execute(
            "SELECT DISTINCT instrument_symbol FROM positions"
            " WHERE status <> 'CLOSED'")} - option_symbols
        for symbol in list(self.rings):
            if symbol not in selected and symbol not in open_symbols:
                self.rings.pop(symbol, None)
        for symbol in list(self._dispatch_blocked):
            if symbol not in selected and symbol not in open_symbols:
                self._dispatch_blocked.pop(symbol, None)
        self._ensure_hydration()
        previous_key = self._feed_scope_key
        scopes = self._feed_channel_symbols()
        if previous_key != self._feed_scope_key:
            if self._feed is not None:
                self._stop_feed()
                if self._feed_thread is not None:
                    self._feed_thread.join(3)
                self._feed_thread = None
            self._feed_symbols = scopes["v2/ticker"]
            self._ensure_feed()

    def _exchange_available(self, exchange: str) -> bool:
        return self._exchange_down_until.get(exchange, 0.0) <= time.time()

    def _mark_api_failure(self, exchange: str) -> None:
        self._exchange_down_until[exchange] = time.time() + 60.0

    def _mark_api_success(self, exchange: str) -> None:
        self._exchange_down_until.pop(exchange, None)

    def _mark_exchange_health(self, exchange: str, ok: bool,
                              error: str, instruments: int = 0) -> None:
        try:
            with self._db_lock:
                existing = self.conn.execute(
                    "SELECT consecutive_failures FROM exchange_health"
                    " WHERE exchange = ?", (exchange,)).fetchone()
                failures = 0 if ok else ((existing[0] if existing else 0) + 1)
                self.conn.execute(
                    "INSERT INTO exchange_health (exchange, status, last_ok_at,"
                    " last_error_at, last_error, consecutive_failures,"
                    " instruments_seen, updated_at) VALUES (?,?,?,?,?,?,?,?)"
                    " ON CONFLICT(exchange) DO UPDATE SET status=excluded.status,"
                    " last_ok_at=COALESCE(excluded.last_ok_at, exchange_health.last_ok_at),"
                    " last_error_at=COALESCE(excluded.last_error_at, exchange_health.last_error_at),"
                    " last_error=excluded.last_error,"
                    " consecutive_failures=excluded.consecutive_failures,"
                    " instruments_seen=excluded.instruments_seen,"
                    " updated_at=excluded.updated_at",
                    (exchange, "OK" if ok else "DEGRADED",
                     _iso(self._clock()) if ok else None,
                     None if ok else _iso(self._clock()),
                     "" if ok else error, failures, instruments,
                     _iso(self._clock())))
        except sqlite3.Error:
            return

    def _upsert_asset(self, asset: str, exchange: str,
                      now: dt.datetime) -> None:
        try:
            with self._db_lock:
                self.conn.execute(
                    "INSERT INTO universe_assets (asset_symbol, asset_name,"
                    " asset_class, authorised, paper_eligible, live_eligible,"
                    " source, first_seen_at, last_seen_at)"
                    " VALUES (?,?,?,1,1,0,?,?,?)"
                    " ON CONFLICT(asset_symbol) DO UPDATE SET"
                    " last_seen_at=excluded.last_seen_at,"
                    " source=excluded.source, authorised=1, paper_eligible=1",
                    (asset, asset, "CRYPTO", exchange, _iso(now), _iso(now)))
        except sqlite3.Error:
            return

    def _feed_loop(self) -> None:
        try:
            self._feed.run()
        except Exception as exc:
            self.log.exception("feed", "public feed loop crashed", exc)
        finally:
            if self._running:
                self._set_feed_status("RECONNECTING")

    def _stop_feed(self) -> None:
        if self._feed is None:
            return
        stop = getattr(self._feed, "stop", None)
        if callable(stop):
            try:
                stop()
            except Exception as exc:
                self.log.exception("feed", "feed stop failed", exc)
        close = getattr(self._feed, "close", None)
        if callable(close):
            try:
                close()
            except Exception as exc:
                self.log.exception("feed", "feed close failed", exc)

    def _stop_workers(self) -> None:
        self._running = False
        self._sweep_stop.set()
        self.resources.teardown()
        current = threading.current_thread()
        for thread in (self._feed_thread, self._sweep_thread):
            if thread is not None and thread is not current:
                thread.join(5)
        self._feed = None
        self._feed_thread = None
        self._sweep_thread = None
        self.rings.clear()
        self.tickers.clear()
        self.order_books.clear()
        self.market_views.clear()
        self.assessments.clear()
        self.regimes_by_underlying.clear()
        self.instrument_matrix = {}
        self.current_regime = None
        self._last_diagnostics.clear()
        with self._telemetry_lock:
            self._scanning = False
            self._last_scan_at = None
        self._set_feed_status("OFFLINE")

    def start(self) -> None:
        self.sync_state(state.Power.POWER_ON)

    def stop(self) -> None:
        self.sync_state(state.Power.POWER_OFF)

    def close(self) -> None:
        self.stop()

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
                now_sweep = _utc(self._clock(), "clock")
                if (self._last_discovery_at is None
                        or (now_sweep - self._last_discovery_at).total_seconds()
                        >= self._discovery_refresh_seconds):
                    self._sync_instruments()
                    self._last_discovery_at = now_sweep
                    self._apply_dynamic_universe()
            except Exception as exc:
                self.log.exception(
                    "sweep", "instrument discovery sweep failed", exc)
            try:
                self._ensure_hydration()
            except Exception as exc:
                self.log.exception("sweep", "candle hydration failed", exc)
            try:
                self._ensure_fresh_tickers()
            except Exception as exc:
                self.log.exception("sweep", "ticker refresh failed", exc)
            try:
                self._ensure_feed()
            except Exception as exc:
                self.log.exception("sweep", "feed restart failed", exc)
            try:
                self._catch_up_closed_bars()
            except Exception as exc:
                self.log.exception("sweep", "closed-bar catch-up failed", exc)
            self._notify()
            try:
                self.run_horology_sweep()
            except Exception as exc:
                self.log.exception("sweep", "horology sweep failed", exc)
                continue

    def _recovery_symbols(self) -> List[str]:
        """Execution symbols whose closed bars must be recovered after a gap.

        The dynamic universe can contain thousands of instruments. Scanning
        all of them with a two-hour REST fetch and a full assessment in one
        sweep starves the HTTP server and the feed thread. Only the frozen
        perpetuals, the native INR pairs and instruments with an open position
        participate; the live feed and the 7-day backfill own the rest.
        """
        ordered: List[str] = []
        seen = set()
        candidates: List[str] = list(universe.PERPETUAL_SYMBOLS.values())
        candidates.extend(universe.SPOT_SYMBOLS.values())
        try:
            with self._db_lock:
                rows = self.conn.execute(
                    "SELECT DISTINCT instrument_symbol FROM positions"
                    " WHERE status <> 'CLOSED'").fetchall()
            candidates.extend(str(row[0]) for row in rows)
        except sqlite3.Error as exc:
            self.log.exception(
                "recovery", "open-position symbol read failed", exc)
        available = set(self.symbols)
        for symbol in candidates:
            if symbol in available and symbol not in seen:
                seen.add(symbol)
                ordered.append(symbol)
        return ordered

    def _catch_up_closed_bars(self) -> int:
        """Recover missed closed bars after a feed gap, once per new bar.

        This is a reconnection recovery path, not a trading poll: it runs only
        when the ring's latest bar is older than one bar interval, fetches the
        public closed-bar history for that window and lets ``CandleRing.add``
        reject duplicates. Each accepted bar is evaluated exactly once.

        The scan is bounded to ``CATCH_UP_BATCH`` fetches and
        ``CATCH_UP_SECONDS`` so a long outage cannot pin the sweep thread (and
        with it the HTTP server) on thousands of dynamic symbols.
        """
        if (not self._clients and self._client is None) or not self._running:
            return 0
        now = _utc(self._clock(), "clock")
        rotation = self._recovery_symbols()
        if rotation:
            start = self._catch_up_cursor % len(rotation)
            rotation = rotation[start:] + rotation[:start]
            self._catch_up_cursor = (start + CATCH_UP_BATCH) % len(rotation)
        recovered = 0
        fetches = 0
        deadline = time.monotonic() + CATCH_UP_SECONDS
        for symbol in rotation:
            if fetches >= CATCH_UP_BATCH or time.monotonic() >= deadline:
                break
            ring = self.rings.get(symbol)
            if ring is None:
                continue
            bars = ring.bars()
            if bars:
                try:
                    last = _utc(dt.datetime.fromisoformat(
                        bars[-1].candle_open_at.replace("Z", "+00:00")),
                        "candle_open_at")
                except (TypeError, ValueError):
                    last = None
                if last is not None and (
                        now - last).total_seconds() < regimes.BAR_SECONDS:
                    continue
            client = self._client_for(symbol)
            if client is None:
                continue
            fetches += 1
            try:
                self._inc_io()
                candles = client.fetch_candles(
                    venues.venue_symbol(symbol),
                    int((now - dt.timedelta(hours=2)).timestamp()),
                    int(now.timestamp()))
            except Exception as exc:
                self.log.exception(
                    "recovery", "closed-bar catch-up fetch failed", exc,
                    {"symbol": symbol})
                continue
            added = False
            for candle in sorted(candles, key=lambda item: item.candle_open_at):
                if ring.add(candle):
                    added = True
            if added:
                recovered += 1
                self._on_bar(symbol)
        return recovered

    def _ensure_hydration(self) -> None:
        """Retry the public 7-day warm-up while the ring is below 160 bars."""
        if (not self._clients and self._client is None) or not self._running:
            return
        for symbol in self.symbols:
            ring = self.rings.get(symbol)
            if ring is not None and len(ring.bars()) < regimes.WARMUP_BARS:
                self._backfill_candles()
                return

    def _ensure_fresh_tickers(self) -> int:
        """Refresh stale public tickers per venue with venue-appropriate calls."""
        if (not self._clients and self._client is None) or not self._running:
            return 0
        now = _utc(self._clock(), "clock")
        refreshed = 0
        for exchange, client in self._clients.items():
            symbols = [symbol for symbol in self.symbols
                       if venues.exchange_for(symbol) == exchange]
            if not symbols:
                continue
            stale = False
            for symbol in symbols:
                ticker = self.tickers.get(symbol)
                if ticker is None:
                    stale = True
                    break
                try:
                    stamped = _utc(dt.datetime.fromisoformat(
                        ticker.timestamp.replace("Z", "+00:00")), "timestamp")
                    if (now - stamped).total_seconds() > 4:
                        stale = True
                        break
                except (TypeError, ValueError):
                    stale = True
                    break
            if not stale:
                continue
            if exchange == venues.DELTA:
                for symbol in symbols:
                    try:
                        self._inc_io()
                        fresh = client.fetch_ticker(venues.venue_symbol(symbol))
                    except Exception as exc:
                        self._mark_api_failure(exchange)
                        self.log.exception(
                            "tickers", "ticker refresh failed", exc,
                            {"exchange": exchange, "symbol": symbol})
                        continue
                    self.tickers[fresh.symbol] = fresh
                    refreshed += 1
                continue
            try:
                self._inc_io()
                batch = client.fetch_tickers()
            except Exception as exc:
                self.log.exception(
                    "tickers", "batch ticker refresh failed", exc,
                    {"exchange": exchange})
                continue
            for fresh in batch:
                if fresh.symbol in self.tickers or fresh.symbol in symbols:
                    self.tickers[fresh.symbol] = fresh
                    refreshed += 1
        return refreshed

    def _refresh_open_quotes(self) -> int:
        """Refresh the public quote for every open position before exit review."""
        if (not self._clients and self._client is None) or not self._running:
            return 0
        try:
            with self._db_lock:
                symbols = [row[0] for row in self.conn.execute(
                    "SELECT DISTINCT instrument_symbol FROM positions"
                    " WHERE status <> 'CLOSED'")]
        except sqlite3.Error:
            return 0
        refreshed = 0
        for symbol in symbols:
            client = self._client_for(symbol)
            if client is None:
                continue
            try:
                self._inc_io()
                ticker = client.fetch_ticker(venues.venue_symbol(symbol))
            except Exception as exc:
                self.log.exception(
                    "tickers", "open-position quote refresh failed", exc,
                    {"symbol": symbol})
                continue
            self.tickers[ticker.symbol] = ticker
            refreshed += 1
        return refreshed

    def _ensure_feed(self) -> None:
        """Restart a dead public feed from the lifecycle sweep.

        The socket adapter intentionally does not retry internally, so the
        reconnection decision stays here, behind the same POWER_OFF teardown.
        """
        if not self._running or not self.symbols:
            return
        if self._feed_thread is not None and self._feed_thread.is_alive():
            return
        self._feed = self._feed_factory(self.handle_event)
        self._feed_thread = threading.Thread(
            target=self._feed_loop, daemon=True, name="sandwich-feed")
        self.resources.register("feed", self._stop_feed)
        self._set_feed_status("RECONNECTING")
        self._feed_thread.start()

    def _nearest_expiry_hours(self, underlying: Optional[str] = None) -> Optional[int]:
        """Hours to the nearest future expiry of the requested underlying."""
        target = underlying or self._primary_underlying
        now = _utc(self._clock(), "clock")
        with self._db_lock:
            row = self.conn.execute(
                "SELECT MIN(expiry_at) FROM instruments WHERE is_active=1"
                " AND underlying=? AND expiry_at IS NOT NULL AND expiry_at > ?",
                (target, _iso(now))).fetchone()
        if row is None or not row[0]:
            return None
        try:
            expiry = _utc(dt.datetime.fromisoformat(
                row[0].replace("Z", "+00:00")), "expiry_at")
        except (TypeError, ValueError):
            return None
        return max(0, int((expiry - now).total_seconds() // 3600))

    def handle_event(self, event: Any) -> None:
        if not self._running:
            return
        self._note_feed_event(event)
        if isinstance(event, delta_client.Candle):
            if event.instrument_symbol not in self.symbols:
                return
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
            bids = tuple(matcher.BookLevel(level.price_micro_usdt,
                                           level.size_contracts)
                         for level in event.bids)
            asks = tuple(matcher.BookLevel(level.price_micro_usdt,
                                           level.size_contracts)
                         for level in event.asks)
            book = matcher.OrderBook(event.symbol, bids=bids, asks=asks)
            try:
                book.validate()
            except matcher.MatcherError:
                return
            self.order_books[event.symbol] = book

    def _on_bar(self, symbol: str) -> None:
        if not self._running:
            return
        ring = self.rings.get(symbol)
        if ring is None:
            return
        self._mark_scan(True)
        try:
            evaluation = regimes.evaluate_regime(
                ring.bars(), continuity=True)
            self._record_regime(symbol, ring, evaluation)
            exchange = venues.exchange_for(symbol)
            underlying = venues.underlying_for(symbol) or symbol
            key = "{0}:{1}".format(exchange, underlying)
            self.regimes_by_underlying[key] = evaluation
            if symbol == self.primary_symbol:
                self.current_regime = evaluation
            try:
                view = signals.build_view(
                    ring.bars(), evaluation.regime_id,
                    self._nearest_expiry_hours(underlying))
            except Exception as exc:
                self.log.exception(
                    "signals", "market view build failed", exc,
                    {"symbol": symbol})
                view = None
            self.market_views[key] = view
            try:
                assessment = intelligence.assess(
                    ring.bars(), symbol, underlying)
            except Exception as exc:
                self.log.exception(
                    "intelligence", "bar assessment failed", exc,
                    {"symbol": symbol})
                assessment = None
            if assessment is not None:
                self.assessments[key] = assessment
                if self._persist_assessment(assessment):
                    self._count_assessment(assessment)
            self._notify()
            if (not self._dispatch_enabled
                    or self._power is not state.Power.AUTOTRADER_RUNNING
                    or self._pipeline is None
                    or assessment is None):
                return
            bar_stamp = assessment.candle_open_at
            if self._dispatched_bars.get(key) == bar_stamp:
                return
            self._dispatched_bars[key] = bar_stamp
            self._last_cycle_bar = bar_stamp
            try:
                with self._db_lock:
                    portfolio = self._portfolio_provider()
                    oracle = self._oracle_for_underlying(underlying, exchange)
                    if oracle is None or portfolio is None:
                        moment = time.monotonic()
                        if moment >= self._dispatch_blocked.get(symbol, 0.0):
                            window = (
                                self._dispatch_retry_window(underlying, exchange)
                                if oracle is None else DISPATCH_RETRY_PRIMARY)
                            self._dispatch_blocked[symbol] = moment + window
                            detail = ("{0}:{1} oracle={2} portfolio={3}"
                                      " tickers={4}").format(
                                exchange, underlying, oracle is not None,
                                portfolio is not None, len(self.tickers))
                            self.log.warning(
                                "dispatch", "dispatch unavailable",
                                {"symbol": symbol, "detail": detail,
                                 "retry_seconds": int(window)})
                            funnel.record(
                                self.conn, funnel.REJECT_STALE,
                                "ORACLE_OR_PORTFOLIO_UNAVAILABLE")
                        self.last_pipeline_result = None
                        return
                    if self._dispatch_blocked.pop(symbol, None) is not None:
                        self.log.info(
                            "dispatch", "dispatch restored",
                            {"symbol": symbol})
                    # Only this instrument's fresh assessment enters the
                    # cycle. Stale assessments from other instruments are not
                    # re-evaluated on every bar; each gets its own cycle when
                    # its bar arrives.
                    fresh_views = {key: view} if view is not None else {}
                    fresh_assessments = {key: assessment}
                    fresh_regimes = {key: evaluation}
                    result = self._pipeline.run_cycle(
                        self._clock(), evaluation, self.order_books,
                        oracle, portfolio, fresh_views,
                        fresh_assessments, fresh_regimes, None)
                    self.last_pipeline_result = result
                    self._emit_pipeline_events(result)
            except Exception as exc:
                self.last_pipeline_result = None
                self.log.exception(
                    "dispatch", "pipeline cycle failed", exc,
                    {"symbol": symbol})
            self._notify()
        finally:
            self._mark_scan(False)

    def _ready_for_cycle(self, bar_stamp: str) -> bool:
        """True when every warm ring has an assessment for this closed bar."""
        expected = 0
        fresh = 0
        try:
            target = _utc(dt.datetime.fromisoformat(
                bar_stamp.replace("Z", "+00:00")), "bar_stamp")
        except (TypeError, ValueError):
            target = _utc(self._clock(), "clock")
        for symbol in self.symbols:
            ring = self.rings.get(symbol)
            if ring is None or len(ring.bars()) < regimes.WARMUP_BARS:
                continue
            try:
                latest = _utc(dt.datetime.fromisoformat(
                    ring.bars()[-1].candle_open_at.replace("Z", "+00:00")),
                    "candle_open_at")
                if (target - latest).total_seconds() > 15 * 60:
                    continue  # stale venue: do not block the ready venues
            except (TypeError, ValueError):
                continue
            key = "{0}:{1}".format(
                venues.exchange_for(symbol),
                venues.underlying_for(symbol) or symbol)
            expected += 1
            assessment = self.assessments.get(key)
            if assessment is not None and assessment.candle_open_at >= bar_stamp:
                fresh += 1
        return expected > 0 and fresh == expected

    def _ready_for_cycle(self, bar_stamp: str) -> bool:
        """True when every hydrated watchlist ring has this closed bar.

        This prevents the first arriving instrument from deciding the whole
        cycle. A venue whose ring is more than two bars stale is excluded so
        one failed REST call cannot freeze all other venues.
        """
        try:
            target = _utc(dt.datetime.fromisoformat(
                bar_stamp.replace("Z", "+00:00")), "bar_stamp")
        except (TypeError, ValueError):
            return True
        expected = 0
        fresh = 0
        for symbol in self.symbols:
            ring = self.rings.get(symbol)
            if ring is None or len(ring.bars()) < regimes.WARMUP_BARS:
                continue
            try:
                latest = _utc(dt.datetime.fromisoformat(
                    ring.bars()[-1].candle_open_at.replace("Z", "+00:00")),
                    "candle_open_at")
            except (TypeError, ValueError):
                continue
            if (target - latest).total_seconds() > 10 * 60:
                continue
            expected += 1
            key = "{0}:{1}".format(
                venues.exchange_for(symbol),
                venues.underlying_for(symbol) or symbol)
            assessment = self.assessments.get(key)
            if (assessment is not None
                    and assessment.candle_open_at >= bar_stamp):
                fresh += 1
        return expected > 0 and fresh == expected

    def _persist_assessment(
            self, assessment: intelligence.DirectionalAssessment) -> bool:
        try:
            with self._db_lock:
                cursor = self.conn.execute(
                    "INSERT OR IGNORE INTO market_assessments"
                    " (instrument_symbol, exchange, underlying, candle_open_at,"
                    " state, confidence, score, observations_json,"
                    " indicators_json, higher_timeframe_json, bars, created_at)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                    (assessment.instrument_symbol,
                     venues.exchange_for(assessment.instrument_symbol),
                     assessment.underlying, assessment.candle_open_at,
                     assessment.state,
                     assessment.confidence, assessment.score,
                     json.dumps([item.as_dict()
                                 for item in assessment.observations],
                                sort_keys=True),
                     json.dumps(dict(assessment.indicators), sort_keys=True),
                     json.dumps(dict(assessment.higher_timeframe),
                                sort_keys=True),
                     assessment.bars, _iso(self._clock())))
                return cursor.rowcount > 0
        except sqlite3.Error:
            return False

    def _count_assessment(
            self, assessment: intelligence.DirectionalAssessment) -> None:
        try:
            with self._db_lock:
                now = self._clock()
                funnel.record(self.conn, funnel.CANDLE,
                              assessment.underlying, moment=now)
                stage = {
                    intelligence.BULLISH: funnel.BULLISH,
                    intelligence.BEARISH: funnel.BEARISH,
                    intelligence.NEUTRAL: funnel.NEUTRAL,
                    intelligence.RANGE: funnel.RANGE,
                    intelligence.HIGH_VOLATILITY: funnel.HIGH_VOL,
                    intelligence.INSUFFICIENT: funnel.INSUFFICIENT,
                }.get(assessment.state)
                if stage:
                    funnel.record(self.conn, stage, assessment.underlying,
                                  moment=now)
        except sqlite3.Error:
            return

    def _mark_scan(self, active: bool) -> None:
        with self._telemetry_lock:
            self._scanning = active
            if active:
                self._last_scan_at = _utc(self._clock(), "clock")

    def _emit_pipeline_events(self, result: Any) -> None:
        if result is None:
            return
        for item in getattr(result, "triggered_candidates", None) or []:
            strategy_id = item.get("strategy_id") or "UNKNOWN"
            self._emit_event(
                "trigger", "cyan",
                "Trigger Hit: {0} conditions satisfied on 5m MarketView".format(
                    strategy_id))
        for veto in getattr(result, "vetoed_candidates", None) or []:
            gate = str(veto.get("gate_id") or "SYS")
            if gate == "SYS":
                continue
            strategy_id = (veto.get("strategy_id")
                           or str(veto.get("candidate_id") or "").split(":")[0]
                           or "UNKNOWN")
            reason = veto.get("reason") or "VETO"
            layer = ("Liquidity Gate" if gate.startswith("L-")
                     else ("Contract Selection" if gate.startswith("C-")
                           else "Layer 4"))
            self._emit_event(
                "veto", "amber",
                "Gate Veto: {0} blocked by {1} ({2}: {3})".format(
                    strategy_id, layer, gate, reason))
        for fill in getattr(result, "executed_trades", None) or []:
            strategy_id = fill.get("strategy_id") or "UNKNOWN"
            symbol = fill.get("instrument_symbol") or "—"
            quantity = fill.get("quantity")
            price = web.format_micro_usdt(fill.get("fill_price_micro_usdt"))
            self._emit_event(
                "entry", "emerald",
                "Paper Entry: {0} | {1} | {2} @ {3} USDT".format(
                    strategy_id, symbol,
                    "—" if quantity is None else quantity,
                    "—" if price is None else price))

    def _record_regime(self, symbol: str, ring: CandleRing,
                       evaluation: regimes.RegimeEvaluation) -> None:
        """Persist the evaluation so the dashboard reads genuine history."""
        bars = ring.bars()
        indicators = {
            key: (None if getattr(evaluation, key) is None
                  else str(getattr(evaluation, key)))
            for key in ("adx", "plus_di", "minus_di", "ema_20", "ema_slope",
                        "atr_14", "atr_percentile", "bbw_percentile")
        }
        diagnostic = evaluation.diagnostic
        indicators["diagnostic"] = (diagnostic.as_dict()
                                    if diagnostic is not None else None)
        with self._db_lock:
            self._last_diagnostics[symbol] = diagnostic
        if not bars:
            return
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
        if (previous is not None and evaluation.regime_id is not None
                and previous != evaluation.regime_id):
            underlying = symbol[:-3] if symbol.endswith("USD") else symbol
            self._emit_event(
                "regime", "violet",
                "Regime Shift: {0} transitioned to {1}".format(
                    underlying, evaluation.regime_id))

    def _notify(self) -> None:
        if self._on_update is None:
            return
        try:
            self._on_update()
        except Exception as exc:
            self.log.exception("telemetry", "dashboard notify failed", exc)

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
        live = [row for row in rows if row[1] == self._primary_underlying
                and _utc(dt.datetime.fromisoformat(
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
        ticker = (self.tickers.get(underlying + "USD")
                  or self.tickers.get(underlying))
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
            oi_total = 0
            turnover_total = 0
            oi_seen = False
            turnover_seen = False
            spreads = []
            for option_type, prefix in (("CALL", "call"), ("PUT", "put")):
                symbol = by_key.get((strike, option_type))
                bid, ask, bid_size, ask_size = self._quote(symbol)
                if bid is not None or ask is not None:
                    priced += 1
                item[prefix + "_bid"] = None if bid is None else _price(bid)
                item[prefix + "_ask"] = None if ask is None else _price(ask)
                item[prefix + "_bid_size"] = bid_size
                item[prefix + "_ask_size"] = ask_size
                liquidity = self._leg_liquidity(symbol, reference)
                item[prefix + "_oi_micro_usdt"] = liquidity["oi"]
                item[prefix + "_turnover_24h_micro_usdt"] = liquidity["turnover"]
                item[prefix + "_spread_bps"] = liquidity["spread_bps"]
                if liquidity["oi"] is not None:
                    oi_total += liquidity["oi"]
                    oi_seen = True
                if liquidity["turnover"] is not None:
                    turnover_total += liquidity["turnover"]
                    turnover_seen = True
                if liquidity["spread_bps"] is not None:
                    spreads.append(liquidity["spread_bps"])
            item["oi_micro_usdt"] = oi_total if oi_seen else None
            item["turnover_24h_micro_usdt"] = (
                turnover_total if turnover_seen else None)
            item["spread_bps"] = max(spreads) if spreads else None
            chain.append(item)
        return {
            "status": "LIVE" if priced else "NO_LIVE_FEED",
            "expiry_at": expiry_at,
            "underlying": underlying,
            "underlying_index_micro_usdt": reference,
            "strikes": chain,
        }

    def _leg_liquidity(self, symbol: Optional[str],
                       index_micro_usdt: Optional[int]) -> Dict[str, object]:
        """Public liquidity for one contract, for the strike ladder.

        Values are taken from the ticker the resolver already uses for the
        Liquidity Gate. Missing values stay ``None``; the UI renders them as
        "—" rather than inventing a number.
        """
        empty = {"oi": None, "turnover": None, "spread_bps": None}
        if not symbol:
            return empty
        ticker = self.tickers.get(symbol)
        if ticker is None:
            return empty
        bid = ticker.best_bid_micro_usdt
        ask = ticker.best_ask_micro_usdt
        index = index_micro_usdt or ticker.index_price_micro_usdt
        spread_bps = None
        if bid and ask and ask > bid and index:
            spread_bps = str(
                (Decimal(ask - bid) * Decimal(10_000) / Decimal(index))
                .quantize(Decimal("0.01")))
        return {
            "oi": ticker.open_interest_micro_usdt,
            "turnover": ticker.turnover_24h_micro_usdt,
            "spread_bps": spread_bps,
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

    def _underlying_marks(self) -> Dict[str, int]:
        """Current public index marks for exit-fee accuracy."""
        marks: Dict[str, int] = {}
        for underlying, symbol in universe.PERPETUAL_SYMBOLS.items():
            ticker = (self.tickers.get(symbol)
                      or self.tickers.get(underlying))
            if ticker is not None and ticker.index_price_micro_usdt > 0:
                marks[underlying] = ticker.index_price_micro_usdt
        return marks

    def run_horology_sweep(self,
                           current_time_utc: Optional[dt.datetime] = None) -> int:
        if current_time_utc is None:
            try:
                self._refresh_open_quotes()
            except Exception as exc:
                self.log.exception(
                    "horology", "open quote refresh failed", exc)
        with self._db_lock:
            return self._run_horology_sweep_locked(current_time_utc)

    def _run_horology_sweep_locked(
            self, current_time_utc: Optional[dt.datetime] = None) -> int:
        now = _utc(current_time_utc or self._clock(), "current_time_utc")
        try:
            direct.accrue_funding(self.conn, self.tickers, now)
        except Exception as exc:
            self.log.exception("horology", "funding accrual failed", exc)
        if self._feed_is_stale():
            dropped = self._drop_stale_open_books()
            if dropped:
                self.log.warning(
                    "horology",
                    "stale feed: using REST quotes for open positions",
                    {"books_dropped": dropped})
        risk_off = self._risk_off()
        closed = position_manager.manage_open_positions(
            self.conn, self.tickers, self.order_books,
            self.matcher_config, direct.DirectConfig(), now,
            self._underlying_marks(), risk_off=risk_off)
        for item in closed:
            try:
                funnel.record(self.conn, funnel.CLOSED, item.reason, moment=now)
                outcome_stage = {
                    "WIN": funnel.WIN, "LOSS": funnel.LOSS,
                    "SCRATCH": funnel.SCRATCH}.get(item.outcome)
                if outcome_stage:
                    funnel.record(self.conn, outcome_stage, item.reason, moment=now)
                pnl = web.format_micro_usdt(item.net_pnl_micro_usdt)
                self._emit_event(
                    "settlement", "gold",
                    "Settled: {0} | P&L: {1} USDT ({2}R) → {3} [{4}]".format(
                        item.strategy_id, "—" if pnl is None else pnl,
                        _r_text(item.r_multiple), item.outcome, item.reason))
                if item.score_delta:
                    stage = (funnel.PROMOTION if item.score_delta > 0
                             else funnel.DEMOTION)
                    funnel.record(self.conn, stage, item.trade_id, moment=now)
                    self._emit_event(
                        "score",
                        "emerald" if item.score_delta > 0 else "crimson",
                        "Experience Update: {0} ({1:+d} pts)".format(
                            item.trade_id, item.score_delta))
                    self._record_bucket_event(item.trade_id, item.score_delta)
            except sqlite3.Error as exc:
                self.log.exception(
                    "scorecard", "closed-trade bookkeeping failed", exc,
                    {"trade_id": item.trade_id})
                continue
        if closed:
            self._notify()
        return len(closed)

    def _risk_off(self) -> bool:
        """True when the Sentinel's daily-loss or drawdown floor is breached."""
        try:
            portfolio = self._portfolio_provider()
        except Exception as exc:
            self.log.exception(
                "sentinel", "risk-off portfolio read failed", exc)
            return False
        if portfolio is None:
            return False
        try:
            daily = (portfolio.realized_pnl_atomic
                     + portfolio.unrealized_pnl_atomic)
            limit = -(self.sentinel_config.max_daily_loss_pct
                      * Decimal(portfolio.equity_start_of_day_atomic))
            drawdown = ((Decimal(portfolio.peak_equity_atomic)
                         - Decimal(portfolio.current_equity_atomic))
                        / Decimal(portfolio.peak_equity_atomic))
            return (Decimal(daily) <= limit
                    or drawdown >= self.sentinel_config.max_drawdown_pct)
        except Exception as exc:
            self.log.exception("sentinel", "risk-off evaluation failed", exc)
            return False

    def _record_bucket_event(self, trade_id: str, score_delta: int) -> None:
        row = self.conn.execute(
            "SELECT strategy_id, regime_id FROM score_events"
            " WHERE trade_id = ?", (trade_id,)).fetchone()
        if row is None:
            return
        score = self.conn.execute(
            "SELECT experience_score FROM strategy_regime_matrix"
            " WHERE strategy_id = ? AND regime_id = ?",
            (row[0], row[1])).fetchone()
        self.conn.execute(
            "INSERT INTO bucket_events (trade_id, strategy_id, regime_id,"
            " event_type, experience_after, created_at)"
            " VALUES (?,?,?,?,?,?)",
            (trade_id, row[0], row[1],
             "PROMOTION" if score_delta > 0 else "DEMOTION",
             0 if score is None else int(score[0]), _iso(self._clock())))


__all__ = [
    "UTC", "MAX_BARS", "SWEEP_SECONDS", "CHANNELS", "EVENT_LIMIT",
    "CandleRing", "Orchestrator",
]
