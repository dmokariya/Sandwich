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
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Callable, Deque, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from app import state, web
from app.adapters import delta_client
from app.domain import intelligence, regimes, sentinel, strategies, signals, universe, venue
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
        underlying = None
        if candle.instrument_symbol.startswith(("C-", "P-")):
            parts = candle.instrument_symbol.split("-")
            if len(parts) > 1:
                underlying = parts[1]
        else:
            underlying = (_PERP_UNDERLYING_BY_SYMBOL.get(candle.instrument_symbol)
                          or _SPOT_UNDERLYING_BY_SYMBOL.get(
                              candle.instrument_symbol))
        if universe.normalize_underlying(underlying) is None:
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
                 primary_symbol: str = "BTCUSD",
                 clock: Optional[Callable[[], dt.datetime]] = None) -> None:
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
        self._feed_symbols: List[str] = list(self.symbols)
        self._option_symbols: List[str] = []
        self._pipeline = proposal_pipeline
        self._oracle_provider = oracle_provider
        self._portfolio_provider = portfolio_provider or self._default_portfolio
        self._directions = dict(directions or {})
        self._on_update = on_update
        self._db_lock = db_lock or threading.RLock()
        self._last_regime: Dict[str, Optional[str]] = {}
        self._last_diagnostics: Dict[str, regimes.RegimeDiagnostic] = {}
        if self._pipeline is None:
            self._pipeline = pipeline.ForwardExecutionPipeline(
                conn, sentinel_config, matcher_config,
                tickers=self.tickers, directions=self._directions,
                portfolio_provider=self._portfolio_provider,
                oracle_provider=self._oracle_for_underlying)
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

    def _default_feed(self, on_event: Callable[[Any], None]):
        return delta_client.DeltaWebSocketFeed(
            list(CHANNELS), self._feed_symbols, on_event=on_event)

    def _default_oracle(self) -> Optional[sentinel.OracleState]:
        return bootstrap.build_oracle(
            self.tickers, self._primary_underlying, self._clock())

    def _oracle_for_underlying(self, underlying: str
                               ) -> Optional[sentinel.OracleState]:
        if self._oracle_provider is not None:
            try:
                return self._oracle_provider(underlying)
            except TypeError:
                try:
                    return self._oracle_provider()
                except Exception:
                    return None
            except Exception:
                return None
        return bootstrap.build_oracle(self.tickers, underlying, self._clock())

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
            ring_counts = {
                symbol: (len(self.rings[symbol].bars())
                         if symbol in self.rings else 0)
                for symbol in self.symbols}
            warmup = bool(self.symbols) and all(
                ring_counts.get(symbol, 0) >= regimes.WARMUP_BARS
                for symbol in self.symbols)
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
                underlying = symbol[:-3] if symbol.endswith("USD") else symbol
                evaluation = self.regimes_by_underlying.get(underlying)
                assessment = self.assessments.get(underlying)
                underlyings[underlying] = {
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
            underlying = symbol[:-3] if symbol.endswith("USD") else symbol
            self.regimes_by_underlying[underlying] = evaluation
            try:
                assessment = intelligence.assess(
                    ring.bars(), symbol, underlying)
                self.assessments[underlying] = assessment
                if self._persist_assessment(assessment):
                    self._count_assessment(assessment)
            except Exception:
                pass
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
        if self._client is None:
            return
        end = int(_utc(self._clock(), "clock").timestamp())
        start = end - 7 * 24 * 3600
        before = {
            symbol: len(self.rings[symbol].bars())
            if symbol in self.rings else 0
            for symbol in self.symbols}
        for symbol in self.symbols:
            ring = self.rings.get(symbol)
            if ring is None or len(ring.bars()) >= regimes.MAX_BARS:
                continue
            try:
                self._inc_io()
                candles = self._client.fetch_candles(symbol, start, end)
            except Exception as exc:
                self._log_hydration_failure(symbol, type(exc).__name__)
                self._emit_event(
                    "hydration", "amber",
                    "Hydration Warning: Public REST retry in 30s ({0})".format(
                        type(exc).__name__))
                continue
            ring.backfill(candles)
            if len(ring.bars()) < regimes.WARMUP_BARS:
                detail = "insufficient_bars:{0}".format(len(ring.bars()))
                self._log_hydration_failure(symbol, detail)
                self._emit_event(
                    "hydration", "amber",
                    "Hydration Warning: Public REST retry in 30s ({0})".format(
                        detail))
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

    def _log_hydration_failure(self, symbol: str, detail: str) -> None:
        try:
            with self._db_lock:
                self.conn.execute(
                    "INSERT INTO system_logs (level, subsystem, message,"
                    " metadata_json) VALUES ('WARNING','hydration',?,?)",
                    ("public candle hydration incomplete for {0}".format(symbol),
                     json.dumps({"symbol": symbol, "detail": detail},
                                sort_keys=True)))
        except Exception:
            pass

    def _sync_instruments(self) -> None:
        """Best-effort public product sync plus a bounded option subscription."""
        if self._client is None:
            return
        try:
            self._inc_io()
            products = self._client.fetch_products()
            self._inc_io()
            tickers = self._client.fetch_tickers()
        except Exception:
            return
        now = _utc(self._clock(), "clock")
        self.tickers.update({ticker.symbol: ticker for ticker in tickers})
        self.instrument_matrix = venue.capability_matrix(products, now)
        spot = {}
        perpetuals = set(universe.PERPETUAL_SYMBOLS.values())
        for ticker in tickers:
            if (ticker.symbol in perpetuals
                    and ticker.index_price_micro_usdt > 0):
                spot[ticker.symbol[:-3]] = ticker.index_price_micro_usdt

        options = []
        for spec in products:
            if spec.instrument_type not in ("CALL", "PUT"):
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
            selected.extend(
                spec.symbol for spec in rows
                if spec.strike_price_micro_usdt in window)

        try:
            with self._db_lock:
                self.conn.execute("BEGIN IMMEDIATE")
                self.conn.execute("UPDATE instruments SET is_active = 0")
                for spec in products:
                    self.conn.execute(
                        "INSERT INTO instruments (instrument_symbol, underlying,"
                        " instrument_type, settlement_currency, quote_currency,"
                        " tick_size_micro_usdt, strike_price_micro_usdt,"
                        " lot_size, contract_multiplier, expiry_at, is_active,"
                        " synced_at) VALUES (?,?,?,?,?,?,?,?,?,?,1,?)"
                        " ON CONFLICT(instrument_symbol) DO UPDATE SET"
                        " underlying=excluded.underlying,"
                        " instrument_type=excluded.instrument_type,"
                        " settlement_currency=excluded.settlement_currency,"
                        " quote_currency=excluded.quote_currency,"
                        " tick_size_micro_usdt=excluded.tick_size_micro_usdt,"
                        " strike_price_micro_usdt=excluded.strike_price_micro_usdt,"
                        " lot_size=excluded.lot_size,"
                        " contract_multiplier=excluded.contract_multiplier,"
                        " expiry_at=excluded.expiry_at, is_active=1,"
                        " synced_at=excluded.synced_at",
                        (spec.symbol, spec.underlying, spec.instrument_type,
                         spec.settlement_currency, spec.quote_currency,
                         spec.tick_size_micro_usdt,
                         spec.strike_price_micro_usdt, spec.lot_size,
                         int(spec.contract_multiplier * 100_000_000),
                         spec.expiry_at, _iso(now)))
                for row in self.instrument_matrix.get("rows", []):
                    if not isinstance(row, dict) or not row.get("symbols"):
                        continue
                    for symbol in row.get("symbols") or ():
                        self.conn.execute(
                            "INSERT INTO instrument_capabilities"
                            " (instrument_symbol, instrument_class, underlying,"
                            " quote_currency, status, liquidity_verified, note,"
                            " captured_at) VALUES (?,?,?,?,?,?,?,?)"
                            " ON CONFLICT(instrument_symbol) DO UPDATE SET"
                            " instrument_class=excluded.instrument_class,"
                            " underlying=excluded.underlying,"
                            " quote_currency=excluded.quote_currency,"
                            " status=excluded.status,"
                            " liquidity_verified=excluded.liquidity_verified,"
                            " note=excluded.note, captured_at=excluded.captured_at",
                            (symbol, row.get("instrument_class"),
                             row.get("underlying"),
                             "INR" if row.get("instrument_class") == "SPOT"
                             else "USDT",
                             str(row.get("status")),
                             0, str(row.get("note") or ""), _iso(now)))
                self.conn.execute("COMMIT")
        except sqlite3.Error:
            if self.conn.in_transaction:
                self.conn.execute("ROLLBACK")
            return

        self._option_symbols = sorted(set(selected))
        self._feed_symbols = list(self.symbols) + self._option_symbols

    def _feed_loop(self) -> None:
        try:
            self._feed.run()
        except Exception:
            pass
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
            except Exception:
                pass
        close = getattr(self._feed, "close", None)
        if callable(close):
            try:
                close()
            except Exception:
                pass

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
                self._ensure_hydration()
            except Exception:
                pass
            try:
                self._ensure_fresh_tickers()
            except Exception:
                pass
            try:
                self._ensure_feed()
            except Exception:
                pass
            try:
                self._catch_up_closed_bars()
            except Exception:
                pass
            self._notify()
            try:
                self.run_horology_sweep()
            except Exception:
                continue

    def _catch_up_closed_bars(self) -> int:
        """Recover missed closed bars after a feed gap, once per new bar.

        This is a reconnection recovery path, not a trading poll: it runs only
        when the ring's latest bar is older than one bar interval, fetches the
        public closed-bar history for that window and lets ``CandleRing.add``
        reject duplicates. Each accepted bar is evaluated exactly once.
        """
        if self._client is None or not self._running:
            return 0
        now = _utc(self._clock(), "clock")
        recovered = 0
        for symbol in self.symbols:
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
            try:
                self._inc_io()
                candles = self._client.fetch_candles(
                    symbol,
                    int((now - dt.timedelta(hours=2)).timestamp()),
                    int(now.timestamp()))
            except Exception:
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
        if self._client is None or not self._running:
            return
        for symbol in self.symbols:
            ring = self.rings.get(symbol)
            if ring is not None and len(ring.bars()) < regimes.WARMUP_BARS:
                self._backfill_candles()
                return

    def _ensure_fresh_tickers(self) -> int:
        """Refresh public tickers when the feed snapshot is stale.

        The Sentinel rejects an oracle older than five seconds. A live socket
        normally satisfies that; after a disconnect the REST recovery here
        restores fresh public marks instead of silently stalling entries. It is
        a data-freshness repair, not a relaxation of the age gate.
        """
        if self._client is None or not self._running:
            return 0
        now = _utc(self._clock(), "clock")
        stale = False
        for symbol in universe.PERPETUAL_SYMBOLS.values():
            ticker = self.tickers.get(symbol)
            if ticker is None:
                stale = True
                break
            try:
                stamped = _utc(dt.datetime.fromisoformat(
                    ticker.timestamp.replace("Z", "+00:00")), "timestamp")
            except (TypeError, ValueError):
                stale = True
                break
            if (now - stamped).total_seconds() > 4:
                stale = True
                break
        if not stale:
            return 0
        refreshed = 0
        for symbol in universe.PERPETUAL_SYMBOLS.values():
            try:
                self._inc_io()
                ticker = self._client.fetch_ticker(symbol)
            except Exception:
                continue
            self.tickers[ticker.symbol] = ticker
            refreshed += 1
        return refreshed

    def _refresh_open_quotes(self) -> int:
        """Refresh the public quote for every open position before exit review."""
        if self._client is None or not self._running:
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
            try:
                self._inc_io()
                ticker = self._client.fetch_ticker(symbol)
            except Exception:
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
            underlying = symbol[:-3] if symbol.endswith("USD") else symbol
            self.regimes_by_underlying[underlying] = evaluation
            if symbol == self.primary_symbol:
                self.current_regime = evaluation
            try:
                view = signals.build_view(
                    ring.bars(), evaluation.regime_id,
                    self._nearest_expiry_hours(underlying))
            except Exception:
                view = None
            self.market_views[underlying] = view
            try:
                assessment = intelligence.assess(
                    ring.bars(), symbol, underlying)
            except Exception:
                assessment = None
            if assessment is not None:
                self.assessments[underlying] = assessment
                if self._persist_assessment(assessment):
                    self._count_assessment(assessment)
            self._notify()
            if (not self._dispatch_enabled
                    or self._power is not state.Power.AUTOTRADER_RUNNING
                    or evaluation.regime_id is None
                    or self._pipeline is None
                    or assessment is None):
                return
            self._ensure_fresh_tickers()
            try:
                with self._db_lock:
                    oracle = self._oracle_for_underlying(underlying)
                    portfolio = self._portfolio_provider()
                    if oracle is None or portfolio is None:
                        funnel.record(
                            self.conn, funnel.REJECT_STALE,
                            "ORACLE_OR_PORTFOLIO_UNAVAILABLE")
                        self.last_pipeline_result = None
                        return
                    result = self._pipeline.run_cycle(
                        self._clock(), evaluation, self.order_books,
                        oracle, portfolio, self.market_views,
                        {underlying: assessment},
                        {underlying: evaluation}, underlying)
                    self.last_pipeline_result = result
                    self._emit_pipeline_events(result)
            except Exception:
                self.last_pipeline_result = None
            self._notify()
        finally:
            self._mark_scan(False)

    def _persist_assessment(
            self, assessment: intelligence.DirectionalAssessment) -> bool:
        try:
            with self._db_lock:
                cursor = self.conn.execute(
                    "INSERT OR IGNORE INTO market_assessments"
                    " (instrument_symbol, underlying, candle_open_at, state,"
                    " confidence, score, observations_json, indicators_json,"
                    " higher_timeframe_json, bars, created_at)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (assessment.instrument_symbol, assessment.underlying,
                     assessment.candle_open_at, assessment.state,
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
            except Exception:
                pass
        with self._db_lock:
            return self._run_horology_sweep_locked(current_time_utc)

    def _run_horology_sweep_locked(
            self, current_time_utc: Optional[dt.datetime] = None) -> int:
        now = _utc(current_time_utc or self._clock(), "current_time_utc")
        try:
            direct.accrue_funding(self.conn, self.tickers, now)
        except Exception:
            pass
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
            except sqlite3.Error:
                continue
        if closed:
            self._notify()
        return len(closed)

    def _risk_off(self) -> bool:
        """True when the Sentinel's daily-loss or drawdown floor is breached."""
        try:
            portfolio = self._portfolio_provider()
        except Exception:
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
        except Exception:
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
