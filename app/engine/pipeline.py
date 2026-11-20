"""Forward candidate resolution and 50-trade dispatch pipeline.

The pipeline is deterministic and structural: it scans the frozen strategy
registry, the validated instrument cache, public L2 books and ticker Greeks.
It contains no retrospective fitting or predictive indicator fit. Missing Greeks, IV,
books or variant direction fail closed by skipping the proposal.
"""
from __future__ import annotations

import dataclasses
import datetime as dt
import hashlib
import json
import math
import sqlite3
import statistics
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from app import logbook
from app.domain import intelligence, regimes, sentinel, strategies, triggers
from app.domain import signals
from app.domain import universe, venues
from app.engine import bootstrap, direct, matcher
from app.engine import funnel

UTC = dt.timezone.utc
DAILY_CEILING = 50
MAX_PROPOSALS_PER_CYCLE = 200
MAX_REJECTIONS = 200
ATM_WIDTH_WINDOW = 5
SETTLEMENT_BUFFER = dt.timedelta(minutes=15)
MICRO = 1_000_000
MULTIPLIER_SCALE = 100_000_000
# Stablecoins and fiat tokens are quote/collateral assets, not directional
# underlyings. A momentum signal on USDCUSDT is a guaranteed loss once the
# 20-bps two-sided slippage floor is applied, so they never enter dispatch.
STABLE_BASE_ASSETS = frozenset({
    "USDT", "USDC", "FDUSD", "DAI", "TUSD", "USDP", "PYUSD", "USD1",
    "RLUSD", "USD", "EUR", "GBP", "INR",
})
DIRECT_STOP_FLOOR = Decimal("0.003")
DIRECT_STOP_CEILING = Decimal("0.020")
TARGET_R_MULTIPLE = Decimal("2.0")
PERP_INITIAL_MARGIN_E8 = 50_000_000  # 50% of notional, venue initial margin
SPOT_MARGIN_E8 = 100_000_000  # spot consumes its full cash notional


class PipelineError(ValueError):
    """Invalid pipeline input or dispatch state."""


@dataclass(frozen=True)
class LiquidityConfig:
    """Frozen Liquidity Gate thresholds (Constitution Article IV §4.6).

    Every value is an integer in the storage scale: money is micro-USDT and the
    funding rate is ``_e8``. Nothing here is a float and nothing is advisory.
    """
    max_spread_bps: int = 5
    min_leg_oi_micro_usdt: int = 50_000 * MICRO
    min_expiry_turnover_micro_usdt: int = 1_000_000 * MICRO
    min_expiry_oi_micro_usdt: int = 250_000 * MICRO
    min_perp_turnover_micro_usdt: int = 5_000_000 * MICRO
    min_perp_oi_micro_usdt: int = 1_000_000 * MICRO
    min_spot_turnover_micro_usdt: int = 50_000 * MICRO
    min_inr_spot_turnover_micro_usdt: int = 5_000 * MICRO
    max_funding_e8: int = 50_000  # 0.05% per 8-hour cycle
    lmax_oi_ratio_pct: int = 25

    def validate(self) -> None:
        values = (
            ("max_spread_bps", self.max_spread_bps),
            ("min_leg_oi_micro_usdt", self.min_leg_oi_micro_usdt),
            ("min_expiry_turnover_micro_usdt",
             self.min_expiry_turnover_micro_usdt),
            ("min_expiry_oi_micro_usdt", self.min_expiry_oi_micro_usdt),
            ("min_perp_turnover_micro_usdt", self.min_perp_turnover_micro_usdt),
            ("min_perp_oi_micro_usdt", self.min_perp_oi_micro_usdt),
            ("min_spot_turnover_micro_usdt", self.min_spot_turnover_micro_usdt),
            ("min_inr_spot_turnover_micro_usdt",
             self.min_inr_spot_turnover_micro_usdt),
            ("max_funding_e8", self.max_funding_e8),
            ("lmax_oi_ratio_pct", self.lmax_oi_ratio_pct),
        )
        for name, value in values:
            if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                raise PipelineError(
                    "{0} must be a non-negative integer".format(name))
        if not 0 < self.lmax_oi_ratio_pct <= 100:
            raise PipelineError("lmax_oi_ratio_pct must be in (0, 100]")


@dataclass(frozen=True)
class LiquidityVerdict:
    """One Gate decision. ``gate_id`` is empty when the leg is approved."""
    approved: bool
    gate_id: str = ""
    reason: str = ""
    metrics: Mapping[str, int] = field(default_factory=dict)

    def as_veto(self, instrument_symbol: str) -> Dict[str, Any]:
        return {
            "candidate_id": instrument_symbol,
            "gate_id": self.gate_id or "L-0",
            "reason": self.reason or "LIQUIDITY_GATE_REJECTED",
        }


def _approved() -> LiquidityVerdict:
    return LiquidityVerdict(True)


class LiquidityGate:
    """Declarative pre-trade contract selection (L-1 … L-7).

    The Gate reads only public data. It never sizes, scores or orders; a
    rejection means the parent candidate is skipped, never substituted. A
    missing measurement fails closed.
    """

    def __init__(self, config: Optional[LiquidityConfig] = None) -> None:
        self.config = config or LiquidityConfig()
        self.config.validate()

    def option_leg(self, symbol: str, ticker: Any, book: Optional[Any],
                   quantity: int, index_micro_usdt: int,
                   expiry_turnover_micro_usdt: int,
                   expiry_oi_micro_usdt: int,
                   side: str = "BUY") -> LiquidityVerdict:
        """Apply L-2 … L-5 to one option leg."""
        cfg = self.config
        bid = ticker.best_bid_micro_usdt
        ask = ticker.best_ask_micro_usdt
        if not bid or not ask or ask <= bid:
            return LiquidityVerdict(False, "L-2", "NO_TWO_SIDED_QUOTE")
        if index_micro_usdt <= 0:
            return LiquidityVerdict(False, "L-3", "NO_UNDERLYING_INDEX")

        # L-3: spread measured against the underlying index, not the premium.
        # Integer comparison: spread/index <= max_spread_bps/10_000.
        if (ask - bid) * 10_000 > index_micro_usdt * cfg.max_spread_bps:
            return LiquidityVerdict(
                False, "L-3", "SPREAD_TOO_WIDE",
                {"spread_micro_usdt": int(ask - bid)})

        # L-4: top-of-book resting size covers the required quantity on the
        # side being traded. L2 is preferred; the venue's quoted size is the
        # accepted fallback and is never treated as deeper than one level.
        buying = str(side).upper() != "SELL"
        resting = 0
        if book is not None:
            levels = book.asks if buying else book.bids
            if levels:
                resting = levels[0].size_contracts
        if resting < quantity:
            quoted = (ticker.ask_size_contracts if buying
                      else ticker.bid_size_contracts) or 0
            resting = max(resting, quoted)
        if resting < quantity:
            return LiquidityVerdict(False, "L-4", "INSUFFICIENT_TOP_OF_BOOK")

        # L-5: expiry-level turnover and open interest.
        if expiry_turnover_micro_usdt < cfg.min_expiry_turnover_micro_usdt:
            return LiquidityVerdict(
                False, "L-5", "EXPIRY_TURNOVER_BELOW_MINIMUM",
                {"turnover_micro_usdt": int(expiry_turnover_micro_usdt)})
        if expiry_oi_micro_usdt < cfg.min_expiry_oi_micro_usdt:
            return LiquidityVerdict(
                False, "L-5", "EXPIRY_OI_BELOW_MINIMUM",
                {"oi_micro_usdt": int(expiry_oi_micro_usdt)})
        return _approved()

    def leg_open_interest(self, symbol: str,
                          ticker: Any, l_max_micro_usdt: int) -> LiquidityVerdict:
        """L-6: leg OI against the lower of the fixed floor and 25% of L_max."""
        cfg = self.config
        oi = ticker.open_interest_micro_usdt
        if oi is None:
            return LiquidityVerdict(False, "L-6", "LEG_OI_UNAVAILABLE")
        floor = min(
            cfg.min_leg_oi_micro_usdt,
            l_max_micro_usdt * cfg.lmax_oi_ratio_pct // 100)
        if oi < max(0, floor):
            return LiquidityVerdict(
                False, "L-6", "LEG_OI_BELOW_MINIMUM",
                {"oi_micro_usdt": int(oi), "floor_micro_usdt": int(floor)})
        return _approved()

    def spot(self, symbol: str, ticker: Any,
             book: Optional[Any],
             quote_currency: str = "USDT") -> LiquidityVerdict:
        """L-8: spot-eligible public quote and turnover.

        Spot has no open interest and no expiry. It is rejected when the venue
        publishes no two-sided quote, when the spread is too wide, when the top
        level cannot cover the paper lot, or when 24h turnover is below the
        perpetual floor (the venue has no separate spot floor).
        """
        cfg = self.config
        bid = ticker.best_bid_micro_usdt
        ask = ticker.best_ask_micro_usdt
        index = ticker.index_price_micro_usdt
        if not bid or not ask or ask <= bid:
            return LiquidityVerdict(False, "L-8", "SPOT_QUOTE_UNAVAILABLE")
        if index <= 0:
            return LiquidityVerdict(False, "L-8", "SPOT_INDEX_UNAVAILABLE")
        if (ask - bid) * 10_000 > index * cfg.max_spread_bps:
            return LiquidityVerdict(False, "L-8", "SPOT_SPREAD_TOO_WIDE")
        turnover = ticker.turnover_24h_micro_usdt
        if turnover is None:
            return LiquidityVerdict(False, "L-8", "SPOT_TURNOVER_UNAVAILABLE")
        floor = (getattr(cfg, "min_inr_spot_turnover_micro_usdt",
                         cfg.min_spot_turnover_micro_usdt)
                 if str(quote_currency).upper() == "INR"
                 else getattr(cfg, "min_spot_turnover_micro_usdt",
                              cfg.min_perp_turnover_micro_usdt))
        if turnover < floor:
            return LiquidityVerdict(False, "L-8", "SPOT_TURNOVER_BELOW_MINIMUM")
        resting = 0
        if book is not None:
            try:
                book.validate()
                if book.asks:
                    resting = book.asks[0].size_contracts
            except Exception:
                resting = 0
        quoted = ticker.ask_size_contracts or 0
        if max(resting, quoted) < 1:
            return LiquidityVerdict(False, "L-8", "SPOT_TOP_OF_BOOK_MISSING")
        return _approved()

    def perpetual(self, symbol: str, ticker: Any,
                  funding_e8: Optional[int]) -> LiquidityVerdict:
        """L-7: perpetual liquidity and funding bounds for a hedge leg."""
        cfg = self.config
        turnover = ticker.turnover_24h_micro_usdt
        oi = ticker.open_interest_micro_usdt
        bid = ticker.best_bid_micro_usdt
        ask = ticker.best_ask_micro_usdt
        index = ticker.index_price_micro_usdt
        if turnover is None or oi is None:
            return LiquidityVerdict(False, "L-7", "PERP_LIQUIDITY_UNAVAILABLE")
        if turnover < cfg.min_perp_turnover_micro_usdt:
            return LiquidityVerdict(False, "L-7", "PERP_TURNOVER_BELOW_MINIMUM")
        if oi < cfg.min_perp_oi_micro_usdt:
            return LiquidityVerdict(False, "L-7", "PERP_OI_BELOW_MINIMUM")
        if not bid or not ask or ask <= bid or index <= 0:
            return LiquidityVerdict(False, "L-7", "PERP_QUOTE_INVALID")
        if (ask - bid) * 10_000 > index * cfg.max_spread_bps:
            return LiquidityVerdict(False, "L-7", "PERP_SPREAD_TOO_WIDE")
        if funding_e8 is not None and abs(funding_e8) > cfg.max_funding_e8:
            return LiquidityVerdict(False, "L-7", "PERP_FUNDING_OUT_OF_BOUNDS")
        if not (ticker.ask_size_contracts or ticker.bid_size_contracts):
            return LiquidityVerdict(False, "L-7", "PERP_TOP_OF_BOOK_MISSING")
        return _approved()



@dataclass(frozen=True)
class CandidateProposal:
    """One structurally eligible candidate.

    Experience score, win rate, sample size, variance and LCB are deliberately
    absent: they are observational diagnostics, never dispatch inputs. Exactly
    one of ``parent_order`` (options) or ``direct_parent`` (perp/spot) is set.
    """
    strategy_id: str
    regime_id: str
    snapshot: sentinel.CandidateSnapshot
    parent_order: Optional[matcher.ParentOrder] = None
    trigger_names: Tuple[str, ...] = ()
    direct_parent: Optional[direct.DirectParent] = None
    signal_key: str = ""
    entry_path: str = "TRIGGER"
    confidence: int = 0
    expected_r: Decimal = Decimal(0)
    rank_score: int = 0
    assessment_state: str = ""

    def validate(self) -> None:
        if self.snapshot.strategy_id != self.strategy_id:
            raise PipelineError("snapshot strategy mismatch")
        if (self.parent_order is None) == (self.direct_parent is None):
            raise PipelineError("exactly one parent expression is required")
        if self.parent_order is not None:
            if self.parent_order.strategy_id != self.strategy_id:
                raise PipelineError("parent strategy mismatch")
            if self.snapshot.candidate_id != self.parent_order.parent_trade_id:
                raise PipelineError("candidate/parent ids differ")
            if self.snapshot.instrument_class != "OPTION":
                raise PipelineError("option parent needs option class")
        else:
            if self.direct_parent.strategy_id != self.strategy_id:
                raise PipelineError("direct strategy mismatch")
            if self.snapshot.candidate_id != self.direct_parent.parent_trade_id:
                raise PipelineError("candidate/parent ids differ")
            if self.snapshot.instrument_class != self.direct_parent.leg.instrument_class:
                raise PipelineError("direct class mismatch")


def signal_key_for(strategy_id: str, underlying: str,
                   candle_open_at: str, direction: str,
                   exchange: str = "DELTA_INDIA") -> str:
    """Stable idempotency key for one original signal event.

    Two evaluations of the same closed bar and the same strategy/direction
    share this key and therefore cannot open a second trade. The next closed
    bar is a genuinely new event and yields a new key.
    """
    return "{0}:{1}:{2}:{3}:{4}".format(
        exchange, strategy_id, underlying, candle_open_at,
        (direction or "SAME").upper())


def trade_id_for(signal_key: str) -> str:
    """Unique, deterministic paper trade id for a signal event."""
    digest = hashlib.sha256(signal_key.encode("utf-8")).hexdigest()[:10]
    parts = signal_key.split(":")
    exchange = parts[0] if parts else "VENUE"
    strategy = parts[1] if len(parts) > 1 else "STRAT"
    underlying = parts[2] if len(parts) > 2 else "UNK"
    stamp = parts[3] if len(parts) > 3 else ""
    compact = stamp.replace("-", "").replace(":", "").replace(".000Z", "")
    compact = compact.replace("Z", "")[:13] or "unknown"
    venue_tag = exchange.replace("BINANCE_SPOT", "BNS").replace(
        "BINANCE_FUTURES", "BNF").replace("DELTA_INDIA", "DLT")
    return "{0}-{1}-{2}-{3}-{4}".format(
        venue_tag, strategy, underlying, compact, digest)


@dataclass(frozen=True)
class PipelineRunResult:
    trades_executed: int
    trades_evaluated: int
    daily_trade_count: int
    ceiling_reached: bool
    regime_id: Optional[str]
    dispatched_candidates: List[str]
    vetoed_candidates: List[Dict[str, Any]]
    # Observational detail for the dashboard telemetry layer only. These
    # fields never participate in eligibility, ordering or dispatch.
    triggered_candidates: List[Dict[str, Any]] = field(default_factory=list)
    executed_trades: List[Dict[str, Any]] = field(default_factory=list)
    rejected_contract: int = 0
    rejected_liquidity: int = 0
    rejected_sentinel: int = 0
    rejected_duplicate: int = 0
    funnel: Mapping[str, int] = field(default_factory=dict)
    assessment_states: Mapping[str, str] = field(default_factory=dict)


def _utc(value: dt.datetime, field: str) -> dt.datetime:
    if not isinstance(value, dt.datetime):
        raise PipelineError("{0} must be a datetime".format(field))
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _iso(value: dt.datetime) -> str:
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _price_distance(amount: int, units: int) -> int:
    """Convert an atomic loss/premium amount into a price distance.

    ``amount`` and the returned distance share the same atomic price unit
    (micro-USDT for USDT instruments, paise for native INR). ``units`` is
    ``quantity * contract_multiplier_e8``. A 0.30% notional loss therefore
    produces a 0.30% price move, not 0.003%: the divisor is the 1e8
    multiplier scale, never the 1e6 micro-USDT scale.
    """
    if units <= 0:
        raise PipelineError("units must be positive")
    return int((Decimal(amount) * Decimal(MULTIPLIER_SCALE)
                / Decimal(units)).to_integral_value(rounding="ROUND_HALF_UP"))


def daily_trade_count(conn: sqlite3.Connection,
                      current_time_utc: dt.datetime) -> int:
    """Distinct paper parents entered during the current IST calendar day.

    Amendment 2.0.0 moved the operational target to 50 entries per
    Asia/Kolkata day. The day boundary is exact (+05:30, no DST).
    """
    current = _utc(current_time_utc, "current_time_utc")
    start, end = funnel.day_bounds_utc(current)
    row = conn.execute(
        "SELECT COUNT(DISTINCT trade_id) FROM orders"
        " WHERE created_at >= ? AND created_at < ?",
        (_iso(start), _iso(end))).fetchone()
    return int(row[0]) if row else 0


def eligible_strategy_ids(regime_id: str) -> List[str]:
    """Return every strategy eligible for the regime, in registry order.

    This is a pure structural filter. No score, sample count, LCB, win rate or
    variance contributes to membership or ordering.
    """
    return [spec.strategy_id for spec in strategies.STRATEGIES
            if regime_id in spec.eligible_regimes]


def atm_strike_width(strikes: Sequence[int], atm_index: int) -> int:
    """Return the tradable strike-width unit around the money.

    Venue ladders are not uniformly spaced: wings widen and a few strikes
    adjacent to ATM may be inserted at half a step. Taking the smallest gap
    anywhere on the ladder targets strikes that are not listed, so every leg
    with a non-zero offset fails closed. The modal gap in the window centred
    on ATM is the interval the contract register calls ``W``.
    """
    if len(strikes) < 2:
        return 0
    left = max(0, atm_index - ATM_WIDTH_WINDOW)
    right = min(len(strikes), atm_index + ATM_WIDTH_WINDOW + 1)
    window = strikes[left:right]
    gaps = [b - a for a, b in zip(window, window[1:]) if b > a]
    if not gaps:
        return 0
    counts: Dict[int, int] = {}
    for gap in gaps:
        counts[gap] = counts.get(gap, 0) + 1
    best = max(counts.values())
    candidates = [gap for gap, count in counts.items() if count == best]
    local = []
    if atm_index + 1 < len(strikes):
        local.append(strikes[atm_index + 1] - strikes[atm_index])
    if atm_index > 0:
        local.append(strikes[atm_index] - strikes[atm_index - 1])
    for gap in local:
        if gap in candidates:
            return gap
    return candidates[0]


class ForwardProposalResolver:
    """Structural, forward-only proposal resolver.

    It evaluates every authorised underlying against its *own* regime, its own
    market view and its own directional assessment. It never applies the BTC
    regime to ETH, SOL or XRP. It selects the execution class in a documented
    order (option first where the thesis is optional, then perpetual, then
    spot) and records why each candidate was rejected.
    """

    def __init__(self, conn: sqlite3.Connection,
                 tickers: Optional[Mapping[str, Any]] = None,
                 directions: Optional[Mapping[str, str]] = None,
                 planned_stop_micro_usdt: Optional[int] = None,
                 liquidity_config: Optional[LiquidityConfig] = None) -> None:
        self.conn = conn
        self.tickers = tickers if tickers is not None else {}
        self.directions = dict(directions or {})
        self.planned_stop_micro_usdt = planned_stop_micro_usdt
        self.current_time_utc: Optional[dt.datetime] = None
        self.gate = LiquidityGate(liquidity_config)
        self.rejections: List[Dict[str, Any]] = []
        try:
            self.inr_rate_paise = bootstrap.usdt_inr_reference_rate_paise(conn)
        except Exception as exc:
            logbook.log_exception(
                "pipeline", "USDT/INR reference rate unavailable;"
                " using frozen fallback", exc)
            self.inr_rate_paise = bootstrap.DEFAULT_USDT_INR_PAISE

    # -- discovery ---------------------------------------------------------
    def _instruments(self, now: dt.datetime) -> Dict[Tuple[str, str], Dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT instrument_symbol, underlying, instrument_type,"
            " strike_price_micro_usdt, lot_size, contract_multiplier,"
            " expiry_at, settlement_currency, quote_currency, exchange,"
            " base_currency, min_order_size_units, quantity_precision"
            " FROM instruments WHERE is_active=1 AND paper_eligible=1"
            " AND (instrument_type IN ('PERP','FUTURE','SPOT')"
            "      OR (expiry_at IS NOT NULL AND expiry_at > ?))"
            " AND (expiry_at IS NULL OR expiry_at > ?)"
            " ORDER BY exchange, underlying, instrument_type, expiry_at,"
            " strike_price_micro_usdt", (_iso(now), _iso(now))).fetchall()
        grouped: Dict[Tuple[str, str], Dict[str, Any]] = {}
        for row in rows:
            underlying = universe.normalize_underlying(row[1])
            if underlying is None:
                continue
            if underlying in STABLE_BASE_ASSETS:
                continue
            exchange = str(row[9] or "DELTA_INDIA")
            bucket = grouped.setdefault((exchange, underlying), {
                "options": [], "PERP": None, "FUTURE": None, "SPOT": None,
                "SPOT_INR": None})
            if row[2] in universe.OPTION_TYPES:
                bucket["options"].append(row)
            elif row[2] in ("PERP", "FUTURE", "SPOT"):
                if bucket[row[2]] is None:
                    bucket[row[2]] = row
                # Keep the native INR pair separately: alphabetical symbol
                # ordering would otherwise always pick the USD pair and the
                # INR path would never be exercised.
                if (row[2] == "SPOT" and bucket["SPOT_INR"] is None
                        and str(row[8] or "").upper() == "INR"):
                    bucket["SPOT_INR"] = row
        return grouped

    def _expiry(self, rows: Sequence[sqlite3.Row], current: dt.datetime,
                kind: str, near_dte_max: Optional[int] = None,
                far_dte_min: Optional[int] = None) -> Optional[str]:
        usable = []
        for text in sorted({row[6] for row in rows if row[6]}):
            try:
                at = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
            except (TypeError, ValueError):
                continue
            if at.tzinfo is None:
                at = at.replace(tzinfo=UTC)
            seconds = (at - current).total_seconds()
            if seconds < SETTLEMENT_BUFFER.total_seconds():
                continue
            dte = seconds / 86400.0
            if kind == "NEAR" and near_dte_max is not None and dte > near_dte_max:
                continue
            if kind == "FAR" and far_dte_min is not None and dte < far_dte_min:
                continue
            usable.append(text)
        if not usable:
            return None
        if kind == "FAR":
            return usable[-1] if usable else None
        return usable[0]

    def _expiry_liquidity(self, underlying: str, expiry: str,
                          rows: Sequence[sqlite3.Row]) -> Tuple[int, int]:
        turnover = 0
        open_interest = 0
        for row in rows:
            if row[1] != underlying or row[6] != expiry:
                continue
            ticker = self.tickers.get(row[0])
            if ticker is None:
                continue
            turnover += int(ticker.turnover_24h_micro_usdt or 0)
            open_interest += int(ticker.open_interest_micro_usdt or 0)
        return turnover, open_interest

    def _reject(self, symbol: str, underlying: str, verdict: LiquidityVerdict,
                reason: str = "") -> None:
        if len(self.rejections) >= MAX_REJECTIONS:
            return
        entry = verdict.as_veto(symbol)
        entry["underlying"] = underlying
        if reason:
            entry["reason"] = reason
        entry["kind"] = "LIQUIDITY" if entry["gate_id"].startswith("L-") \
            else "CONTRACT"
        self.rejections.append(entry)

    def _reject_contract(self, symbol: str, underlying: str,
                         reason: str) -> None:
        if len(self.rejections) >= MAX_REJECTIONS:
            return
        self.rejections.append({
            "candidate_id": symbol, "gate_id": "C-0", "reason": reason,
            "underlying": underlying, "kind": "CONTRACT"})

    def drain_rejections(self) -> List[Dict[str, Any]]:
        drained = self.rejections
        self.rejections = []
        return drained

    # -- option greeks -----------------------------------------------------
    def _bsm(self, ticker: Any, spot: int, strike: int,
             expiry: dt.datetime, now: dt.datetime, option_type: str,
             multiplier_e8: int) -> Tuple[Optional[Decimal], Optional[int]]:
        if ticker.delta is not None and ticker.vega_micro_usdt is not None:
            return ticker.delta, ticker.vega_micro_usdt
        if ticker.iv is None:
            return None, None
        seconds = (expiry - now).total_seconds()
        if seconds <= 0:
            return None, None
        t = seconds / (365.0 * 24.0 * 3600.0)
        sigma = float(ticker.iv)
        if sigma <= 0:
            return None, None
        s = spot / 1_000_000.0
        k = strike / 1_000_000.0
        try:
            d1 = (math.log(s / k) + 0.5 * sigma * sigma * t) / (
                sigma * math.sqrt(t))
            normal = statistics.NormalDist()
            delta = (normal.cdf(d1) if option_type == "CALL"
                     else normal.cdf(d1) - 1.0)
            # Per base-unit vega. The caller applies quantity × contract
            # multiplier exactly once, matching the delta normalization.
            vega_usdt = s * math.sqrt(t) * normal.pdf(d1) * 0.01
            return Decimal(str(delta)), int(round(vega_usdt * 1_000_000))
        except (ValueError, ZeroDivisionError):
            return None, None

    def _premium(self, price: int, quantity: int, multiplier_e8: int) -> int:
        return (price * quantity * multiplier_e8 + 99_999_999) // 100_000_000

    def _quote_book(self, ticker: Any) -> Optional[matcher.OrderBook]:
        bid = ticker.best_bid_micro_usdt
        ask = ticker.best_ask_micro_usdt
        if not bid or not ask or ask <= bid:
            return None
        return matcher.OrderBook(
            ticker.symbol,
            bids=(matcher.BookLevel(bid, max(1, ticker.bid_size_contracts or 1)),),
            asks=(matcher.BookLevel(ask, max(1, ticker.ask_size_contracts or 1)),))

    # -- entry gates -------------------------------------------------------
    def _state_ok(self, spec: strategies.StrategySpec,
                  assessment: Optional[intelligence.DirectionalAssessment],
                  direction: Optional[str]) -> bool:
        if assessment is None:
            return True
        if assessment.state == intelligence.INSUFFICIENT:
            return False
        if spec.assessment_states and assessment.state not in spec.assessment_states:
            return False
        if direction and assessment.direction and direction != assessment.direction:
            return False
        return True

    def _assessment_entry(self, spec: strategies.StrategySpec,
                          assessment: Optional[intelligence.DirectionalAssessment],
                          direction: Optional[str]) -> bool:
        if assessment is None or assessment.state == intelligence.INSUFFICIENT:
            return False
        if spec.assessment_states and assessment.state not in spec.assessment_states:
            return False
        if spec.requires_direction and assessment.direction and direction != assessment.direction:
            return False
        # If the strategy was declared compatible by the intelligence engine for this state:
        if assessment.compatible_strategies and spec.strategy_id in assessment.compatible_strategies:
            return True
        # If specific observations are configured, check for supporting weights
        if spec.assessment_observations:
            weights = {item.name: item.weight for item in assessment.observations}
            signed = direction != "PUT"
            for name in spec.assessment_observations:
                weight = weights.get(name, 0)
                if weight == 0 and name == "mtf":
                    weight = weights.get("mtf_partial", 0)
                if weight != 0 and ((weight > 0) == signed):
                    return True
            return False
        return bool(spec.assessment_states and assessment.state in spec.assessment_states)

    # -- candidate construction -------------------------------------------
    def resolve_candidate_proposals(
            self,
            current_regime: regimes.RegimeEvaluation,
            order_books: Mapping[str, matcher.OrderBook],
            oracle_state: sentinel.OracleState,
            eligible_ids: List[str],
            market_views: Optional[Mapping[str, signals.MarketView]] = None,
            assessments: Optional[Mapping[str, intelligence.DirectionalAssessment]] = None,
            regime_by_underlying: Optional[Mapping[str, regimes.RegimeEvaluation]] = None,
            underlying_filter: Optional[str] = None,
    ) -> List[CandidateProposal]:
        if not market_views:
            return []
        now = _utc(self.current_time_utc or dt.datetime.now(UTC),
                   "current_time_utc")
        self.rejections = []
        grouped = self._instruments(now)
        proposals: List[CandidateProposal] = []
        live_ids = ([spec.strategy_id for spec in strategies.STRATEGIES]
                    if regime_by_underlying is not None else list(eligible_ids))
        for (exchange, underlying) in sorted(grouped):
            view_key = "{0}:{1}".format(exchange, underlying)
            if underlying_filter and underlying_filter not in (
                    view_key, underlying, exchange):
                continue
            bucket = grouped[(exchange, underlying)]
            regime = None
            if regime_by_underlying is not None:
                regime = (regime_by_underlying.get(view_key)
                          or regime_by_underlying.get(underlying))
            else:
                regime = current_regime
            if regime is None or regime.regime_id is None:
                self._reject_contract(underlying, underlying, "NO_REGIME")
                continue
            view = (market_views.get(view_key)
                    or market_views.get(underlying)
                    or market_views.get(underlying + "USD"))
            if view is None:
                self._reject_contract(underlying, underlying, "NO_MARKET_VIEW")
                continue
            assessment = None
            if assessments is not None:
                assessment = (assessments.get(view_key)
                              or assessments.get(underlying))
                if assessment is None:
                    self._reject_contract(
                        underlying, underlying, "NO_ASSESSMENT")
                    continue
            for strategy_id in live_ids:
                try:
                    spec = strategies.get_strategy(strategy_id)
                except strategies.StrategyError:
                    continue
                if regime.regime_id not in spec.eligible_regimes:
                    continue
                trigger = triggers.trigger_for(strategy_id)
                if trigger is None:
                    continue
                try:
                    triggered = trigger.triggered(view)
                except Exception as exc:
                    logbook.log_exception(
                        "triggers", "trigger evaluation failed", exc,
                        {"strategy_id": str(strategy_id)})
                    triggered = False
                direction = self.directions.get(strategy_id)
                if not direction and triggered and trigger.direction_for is not None:
                    try:
                        direction = trigger.direction_for(view)
                    except Exception as exc:
                        logbook.log_exception(
                            "triggers", "trigger direction resolution failed",
                            exc, {"strategy_id": str(strategy_id)})
                        direction = None
                if not direction and assessment is not None:
                    direction = assessment.direction
                if not direction and spec.variants:
                    self._reject_contract(
                        strategy_id, underlying, "DIRECTION_UNAVAILABLE")
                    continue
                if not direction:
                    direction = spec.legs[0].option_type
                if spec.requires_direction and assessment is not None:
                    if assessment.state in (intelligence.BULLISH,
                                            intelligence.BEARISH) and \
                            direction != assessment.direction:
                        self._reject_contract(
                            strategy_id, underlying, "ASSESSMENT_DIRECTION")
                        continue
                entry_path = "TRIGGER" if triggered else ""
                if not entry_path and self._assessment_entry(
                        spec, assessment, direction):
                    entry_path = "ASSESSMENT"
                if not entry_path:
                    continue
                if assessment is not None and not self._state_ok(
                        spec, assessment, direction):
                    self._reject_contract(
                        strategy_id, underlying, "ASSESSMENT_STATE")
                    continue
                bar_stamp = _bar_stamp(view, regime)
                key = signal_key_for(
                    strategy_id, underlying, bar_stamp, direction, exchange)
                if self.conn.execute(
                        "SELECT 1 FROM signal_events WHERE signal_key = ?"
                        " LIMIT 1", (key,)).fetchone() is not None:
                    self._reject_contract(
                        strategy_id, underlying, "DUPLICATE_SIGNAL")
                    continue
                funnel.record(self.conn, funnel.SIGNAL, strategy_id, moment=now)
                proposal = None
                # Native INR spot is a first-class expression for bullish
                # directional strategies on Delta INR pairs. Without this
                # preference a liquid option/perp would always shadow it and
                # the INR wallet would never be exercised.
                prefer_inr_spot = (
                    exchange == venues.DELTA
                    and spec.strategy_id in ("STRAT-01", "STRAT-12")
                    and direction != "PUT"
                    and bucket["SPOT_INR"] is not None)
                if prefer_inr_spot and "SPOT" in spec.execution_classes:
                    proposal = self._resolve_direct(
                        spec, underlying, bucket["SPOT_INR"], order_books,
                        regime, now, direction, key, bar_stamp, entry_path,
                        trigger.names, assessment, exchange)
                if proposal is None and (
                        "OPTION" in spec.execution_classes and bucket["options"]):
                    proposal = self._resolve_option(
                        spec, underlying, bucket["options"], order_books,
                        oracle_state, regime, now, direction, key,
                        bar_stamp, entry_path, trigger.names, assessment,
                        exchange)
                if proposal is None and (
                        "PERP" in spec.execution_classes and bucket["PERP"]):
                    proposal = self._resolve_direct(
                        spec, underlying, bucket["PERP"], order_books,
                        regime, now, direction, key, bar_stamp, entry_path,
                        trigger.names, assessment, exchange)
                if proposal is None and (
                        "SPOT" in spec.execution_classes and bucket["SPOT"]
                        and direction != "PUT"):
                    proposal = self._resolve_direct(
                        spec, underlying, bucket["SPOT"], order_books,
                        regime, now, direction, key, bar_stamp, entry_path,
                        trigger.names, assessment, exchange)
                if proposal is None:
                    self._reject_contract(
                        strategy_id, underlying, "NO_EXECUTABLE_CONTRACT")
                    continue
                proposals.append(proposal)
        return proposals

    def _resolve_option(self, spec, underlying, option_rows, order_books,
                        oracle_state, regime, now, direction, signal_key,
                        bar_stamp, entry_path, trigger_names, assessment=None,
                        exchange="DELTA_INDIA"):
        try:
            resolved = spec.resolve(direction)
        except strategies.StrategyError:
            self._reject_contract(spec.strategy_id, underlying,
                                  "VARIANT_UNRESOLVED")
            return None
        expiries = {}
        for leg in resolved.legs:
            expiry = self._expiry(
                option_rows, now, leg.expiry,
                near_dte_max=spec.near_dte_max,
                far_dte_min=spec.far_dte_min)
            if expiry is None:
                self._reject_contract(spec.strategy_id, underlying,
                                      "EXPIRY_UNAVAILABLE")
                return None
            expiries[leg.expiry] = expiry
        chosen = next(iter(expiries.values()))
        base_rows = [row for row in option_rows if row[6] == chosen]
        if not base_rows:
            self._reject_contract(spec.strategy_id, underlying,
                                  "NO_STRIKE_LADDER")
            return None
        strikes = sorted({row[3] for row in base_rows})
        if len(strikes) < 2:
            self._reject_contract(spec.strategy_id, underlying,
                                  "STRIKE_LADDER_TOO_SHORT")
            return None
        spot = oracle_state.index_price_micro_usdt
        for row in base_rows:
            ticker = self.tickers.get(row[0])
            if ticker is not None and ticker.index_price_micro_usdt:
                spot = ticker.index_price_micro_usdt
                break
        if spec.strike_anchor == "MAX_OI":
            oi_by_strike: Dict[int, int] = {}
            for row in base_rows:
                ticker = self.tickers.get(row[0])
                if ticker is None or ticker.open_interest_micro_usdt is None:
                    continue
                strike_value = int(row[3])
                oi_by_strike[strike_value] = (
                    oi_by_strike.get(strike_value, 0)
                    + int(ticker.open_interest_micro_usdt))
            if not oi_by_strike:
                self._reject_contract(spec.strategy_id, underlying,
                                      "MAX_OI_UNAVAILABLE")
                return None
            best_oi = max(oi_by_strike.values())
            candidates = [value for value, oi in oi_by_strike.items()
                          if oi == best_oi]
            atm = min(candidates, key=lambda value: abs(value - spot))
        else:
            atm = min(strikes, key=lambda value: abs(value - spot))
        atm_index = strikes.index(atm)
        width = atm_strike_width(strikes, atm_index)
        if width <= 0:
            self._reject_contract(spec.strategy_id, underlying,
                                  "ATM_WIDTH_UNAVAILABLE")
            return None
        by_key = {(row[6], row[2], row[3]): row for row in option_rows}
        liquidity: Dict[str, Tuple[int, int]] = {}
        for expiry in set(expiries.values()):
            liquidity[expiry] = self._expiry_liquidity(
                underlying, expiry, option_rows)
        legs = []
        leg_meta = []
        for leg in resolved.legs:
            expiry = expiries[leg.expiry]
            expiry_turnover, expiry_oi = liquidity[expiry]
            strike = atm + leg.strike_offset_w * width
            row = by_key.get((expiry, leg.option_type, strike))
            if row is None:
                self._reject_contract(spec.strategy_id, underlying,
                                      "STRIKE_NOT_LISTED")
                return None
            symbol = row[0]
            ticker = self.tickers.get(symbol)
            if ticker is None:
                self._reject_contract(symbol, underlying, "NO_TICKER")
                return None
            book = order_books.get(symbol)
            if book is None:
                book = self._quote_book(ticker)
            if book is None:
                self._reject_contract(symbol, underlying, "NO_TWO_SIDED_BOOK")
                return None
            try:
                book.validate()
                multiplier_e8 = int(row[5])
                lot_size = int(row[4])
                if multiplier_e8 <= 0 or lot_size <= 0:
                    self._reject_contract(symbol, underlying,
                                          "INVALID_METADATA")
                    return None
                verdict = self.gate.option_leg(
                    symbol, ticker, order_books.get(symbol), leg.ratio,
                    int(ticker.index_price_micro_usdt or spot),
                    expiry_turnover, expiry_oi,
                    side="BUY" if leg.side == "LONG" else "SELL")
                if not verdict.approved:
                    self._reject(symbol, underlying, verdict)
                    return None
                order_leg = matcher.OrderLeg(
                    instrument_symbol=symbol, underlying=underlying,
                    option_type=leg.option_type, side=(
                        "BUY" if leg.side == "LONG" else "SELL"),
                    quantity=leg.ratio, contract_multiplier_e8=multiplier_e8,
                    strike_price_micro_usdt=strike, lot_size=lot_size,
                    book=book, ltp_micro_usdt=ticker.mark_price_micro_usdt,
                    underlying_mark_micro_usdt=ticker.index_price_micro_usdt,
                    expiry_at=expiry, exchange=exchange)
                legs.append(order_leg)
                leg_meta.append((order_leg, dt.datetime.fromisoformat(
                    expiry.replace("Z", "+00:00"))))
            except (matcher.MatcherError, TypeError, ValueError):
                self._reject_contract(symbol, underlying, "BOOK_OR_METADATA")
                return None
        trade_id = trade_id_for(signal_key)
        buy = sum(self._premium(
            min(level.price_micro_usdt for level in leg.book.asks),
            leg.quantity, leg.contract_multiplier_e8)
            for leg in legs if leg.side == "BUY")
        sell = sum(self._premium(
            max(level.price_micro_usdt for level in leg.book.bids),
            leg.quantity, leg.contract_multiplier_e8)
            for leg in legs if leg.side == "SELL")
        net_debit = max(0, buy - sell)
        net_credit = max(0, sell - buy)
        width_atomic = (width * legs[0].contract_multiplier_e8
                        + 99_999_999) // 100_000_000
        try:
            base = strategies.RiskInputs(
                premium_atomic=buy, net_debit_atomic=net_debit,
                net_credit_atomic=net_credit, width_atomic=width_atomic,
                friction_atomic=0, planned_stop_atomic=1, lots=1)
            lmax = strategies.l_max_atomic(spec, base)
            for leg in legs:
                leg_ticker = self.tickers[leg.instrument_symbol]
                verdict = self.gate.leg_open_interest(
                    leg.instrument_symbol, leg_ticker, lmax)
                if not verdict.approved:
                    self._reject(leg.instrument_symbol, underlying, verdict)
                    return None
            stop_amount, target_amount = strategies.exit_amounts(spec, lmax)
            stop = self.planned_stop_micro_usdt or stop_amount
            if stop <= 0 or stop > lmax:
                self._reject_contract(spec.strategy_id, underlying,
                                      "STOP_BOUNDS")
                return None
            bounds = strategies.risk_bounds(spec, strategies.RiskInputs(
                premium_atomic=buy, net_debit_atomic=net_debit,
                net_credit_atomic=net_credit, width_atomic=width_atomic,
                friction_atomic=0, planned_stop_atomic=stop, lots=1))
        except strategies.StrategyError:
            self._reject_contract(spec.strategy_id, underlying,
                                  "RISK_BOUND_INVALID")
            return None

        # A target smaller than the round-trip cost is a guaranteed loss even
        # when it is hit. Fail closed instead of dispatching a doomed parent.
        if target_amount <= matcher.estimate_round_trip_friction(legs):
            self._reject_contract(spec.strategy_id, underlying,
                                  "EDGE_BELOW_COSTS")
            return None

        delta = Decimal(0)
        vega = 0
        notional = 0
        for leg, expiry in leg_meta:
            ticker = self.tickers[leg.instrument_symbol]
            leg_delta, leg_vega = self._bsm(
                ticker, ticker.index_price_micro_usdt,
                leg.strike_price_micro_usdt, expiry, now,
                leg.option_type, leg.contract_multiplier_e8)
            if leg_delta is None or leg_vega is None:
                self._reject_contract(leg.instrument_symbol, underlying,
                                      "GREEKS_UNAVAILABLE")
                return None
            sign = 1 if leg.side == "BUY" else -1
            normalized = sentinel.normalize_delta(
                leg_delta, leg.quantity, leg.contract_multiplier_e8)
            delta += sign * normalized
            vega += sign * int(
                Decimal(leg_vega) * Decimal(leg.quantity)
                * Decimal(leg.contract_multiplier_e8)
                / Decimal(100_000_000))
            notional += int(abs(normalized) * Decimal(spot))

        parent = matcher.ParentOrder(
            parent_trade_id=trade_id, strategy_id=spec.strategy_id,
            regime_id=regime.regime_id, settlement_currency="USDT",
            legs=tuple(legs),
            margin_required_micro_usdt=bounds.r_contract_atomic,
            r_contract_micro_usdt=bounds.r_contract_atomic,
            r_plan_micro_usdt=stop,
            signal_key=signal_key,
            signal_metadata={
                "underlying": underlying, "candle_open_at": bar_stamp,
                "direction": direction or "SAME"})
        try:
            parent.validate()
        except matcher.MatcherError:
            self._reject_contract(spec.strategy_id, underlying,
                                  "PARENT_INVALID")
            return None
        snapshot = sentinel.CandidateSnapshot(
            candidate_id=trade_id, strategy_id=spec.strategy_id,
            underlying=underlying,
            margin_required_atomic=bounds.r_contract_atomic,
            delta_candidate=delta,
            vega_candidate_micro_usdt=vega,
            r_contract_atomic=bounds.r_contract_atomic,
            instrument_class="OPTION",
            underlying_notional_atomic=notional,
            signal_key=signal_key, exchange=exchange)
        confidence = assessment.confidence if assessment is not None else 0
        expected_r = (Decimal(target_amount) / Decimal(stop)
                      if stop > 0 else Decimal(0))
        return CandidateProposal(
            strategy_id=spec.strategy_id, regime_id=regime.regime_id,
            snapshot=snapshot, parent_order=parent,
            trigger_names=tuple(trigger_names), signal_key=signal_key,
            entry_path=entry_path, confidence=confidence,
            expected_r=expected_r,
            rank_score=confidence * 1000 + min(
                5000, int(expected_r * 1000)),
            assessment_state=(assessment.state if assessment is not None
                              else ""))

    def _resolve_direct(self, spec, underlying, row, order_books, regime, now,
                        direction, signal_key, bar_stamp, entry_path,
                        trigger_names, assessment, exchange="DELTA_INDIA"):
        symbol = row[0]
        instrument_class = str(row[2]) if row[2] in (
            "PERP", "FUTURE", "SPOT") else "SPOT"
        ticker = self.tickers.get(symbol)
        if ticker is None:
            self._reject_contract(symbol, underlying, "NO_TICKER")
            return None
        venue_quote = _quote_currency(row)
        inr_rate = self.inr_rate_paise
        inr_native = (instrument_class == "SPOT" and venue_quote == "INR")
        if inr_native:
            # Native INR paper spot: all internal prices are paise.
            ticker = dataclasses.replace(
                ticker,
                turnover_24h_micro_usdt=(
                    int(ticker.turnover_24h_micro_usdt or 0) * 100
                    // max(1, inr_rate)))
            book = order_books.get(symbol)
            if book is not None:
                book = _inr_book_to_paise(book)
        elif venue_quote not in ("USDT", "USD"):
            self._reject_contract(
                symbol, underlying, "UNSUPPORTED_QUOTE_CURRENCY")
            return None
        else:
            book = order_books.get(symbol)
        if book is None:
            book = self._quote_book(ticker)
        if book is None:
            self._reject_contract(symbol, underlying, "NO_TWO_SIDED_BOOK")
            return None
        try:
            book.validate()
        except matcher.MatcherError:
            self._reject_contract(symbol, underlying, "INVALID_BOOK")
            return None
        if instrument_class in ("PERP", "FUTURE"):
            verdict = self.gate.perpetual(
                symbol, ticker, ticker.funding_rate_e8)
        else:
            verdict = self.gate.spot(symbol, ticker, book, venue_quote)
        if not verdict.approved:
            self._reject(symbol, underlying, verdict)
            return None
        side = "BUY" if direction != "PUT" else "SELL"
        if instrument_class == "SPOT":
            if side == "SELL":
                self._reject_contract(symbol, underlying,
                                      "SPOT_SHORT_UNSUPPORTED")
                return None
        mark = int(ticker.mark_price_micro_usdt)
        if inr_native:
            mark = max(1, mark // 10_000)  # INR micro -> paise
        if mark <= 0:
            self._reject_contract(symbol, underlying, "NO_MARK_PRICE")
            return None
        lot_size = int(row[4])
        if instrument_class == "SPOT" and exchange == "DELTA_INDIA":
            multiplier_e8 = universe.spot_multiplier_e8(underlying) or 0
            quantity = universe.spot_quantity(underlying) or 0
            margin_rate = SPOT_MARGIN_E8
        else:
            multiplier_e8 = int(row[5])
            quantity = max(1, lot_size)
            margin_rate = (SPOT_MARGIN_E8 if instrument_class == "SPOT"
                           else PERP_INITIAL_MARGIN_E8)
        if multiplier_e8 <= 0 or quantity <= 0 or lot_size <= 0:
            self._reject_contract(symbol, underlying, "INVALID_METADATA")
            return None
        notional = direct.notional_micro_usdt(mark, quantity, multiplier_e8)
        notional_micro = (_paise_to_micro(notional, inr_rate)
                          if inr_native else notional)
        fraction = (intelligence.atr_stop_fraction(
            assessment, DIRECT_STOP_FLOOR, DIRECT_STOP_CEILING)
            if assessment is not None else DIRECT_STOP_FLOOR)
        ratio = (spec.exit_policy.target_fraction / spec.exit_policy.stop_fraction
                 if spec.exit_policy.stop_fraction > 0
                 else TARGET_R_MULTIPLE)
        ratio = max(Decimal("1.0"), ratio)
        stop_amount = max(1, int((Decimal(notional) * fraction)
                                 .to_integral_value(rounding="ROUND_HALF_UP")))
        target_amount = max(1, int((Decimal(stop_amount) * ratio)
                                   .to_integral_value(rounding="ROUND_HALF_UP")))
        # The same cost gate as options: if the planned target cannot cover
        # fees, GST and the exit slippage, the trade is a guaranteed loser.
        if target_amount <= direct.estimate_round_trip_friction(
                notional, instrument_class, side):
            self._reject_contract(spec.strategy_id, underlying,
                                  "EDGE_BELOW_COSTS")
            return None
        units = quantity * multiplier_e8
        stop_distance = _price_distance(stop_amount, units)
        target_distance = _price_distance(target_amount, units)
        if side == "BUY":
            stop_price = max(1, mark - stop_distance)
            target_price = mark + target_distance
        else:
            stop_price = mark + stop_distance
            target_price = max(1, mark - target_distance)
        r_contract = max(notional, stop_amount)
        margin = (notional * margin_rate + 99_999_999) // 100_000_000
        r_contract_micro = (_paise_to_micro(r_contract, inr_rate)
                            if inr_native else r_contract)
        margin_micro = (_paise_to_micro(margin, inr_rate)
                        if inr_native else margin)
        r_plan_for_parent = stop_amount
        trade_id = trade_id_for(signal_key)
        # Liquidation-distance metadata. This is a conservative paper estimate
        # from the initial/maintenance margin, not an exchange liquidation
        # engine. It is stored so the risk is visible rather than ignored.
        maintenance = (notional * 25 + 99) // 100
        margin_room = max(0, margin - maintenance)
        if instrument_class == "PERP" and units > 0:
            distance = _price_distance(margin_room, units)
            liquidation = (max(1, mark - distance) if side == "BUY"
                           else mark + distance)
        else:
            liquidation = 0
        try:
            parent = direct.DirectParent(
                parent_trade_id=trade_id, strategy_id=spec.strategy_id,
                regime_id=regime.regime_id,
                leg=direct.DirectLeg(
                    instrument_symbol=symbol, underlying=underlying,
                    instrument_class=instrument_class, side=side,
                    quantity=quantity,
                    contract_multiplier_e8=multiplier_e8,
                    lot_size=lot_size, book=book, mark_micro_usdt=mark,
                    quote_currency=(
                        "INR" if inr_native
                        else ("USDT" if venue_quote == "USD" else venue_quote)),
                    funding_rate_e8=ticker.funding_rate_e8,
                    exchange=exchange),
                margin_required_micro_usdt=margin_micro,
                r_contract_micro_usdt=r_contract_micro,
                r_plan_micro_usdt=r_plan_for_parent,
                stop_price_micro_usdt=stop_price,
                target_price_micro_usdt=target_price,
                signal_key=signal_key,
                settlement_currency=("INR" if inr_native else "USDT"),
                exit_metadata={
                    "underlying": underlying, "candle_open_at": bar_stamp,
                    "expiry_at": (str(row[6]) if instrument_class == "FUTURE"
                                  and row[6] else ""),
                    "direction": direction or "SAME",
                    "atr_stop_fraction": str(fraction),
                    "target_r_multiple": str(ratio),
                    "venue_quote_currency": venue_quote,
                    "inr_rate_paise": inr_rate,
                    "native_mark_micro": (
                        int(self.tickers[symbol].mark_price_micro_usdt)
                        if venue_quote == "INR" else 0),
                    "r_plan_paise": (stop_amount if inr_native else 0),
                    "entry_price_paise": (mark if inr_native else 0),
                    "native_settlement": ("INR" if inr_native else "USDT"),
                    "initial_margin_micro_usdt": margin,
                    "maintenance_margin_micro_usdt": maintenance,
                    "liquidation_price_micro_usdt": liquidation,
                })
            parent.validate()
        except direct.DirectError:
            self._reject_contract(spec.strategy_id, underlying,
                                  "DIRECT_PARENT_INVALID")
            return None
        unit_delta = (Decimal(quantity) * Decimal(multiplier_e8)
                      / Decimal(100_000_000))
        delta = unit_delta if side == "BUY" else -unit_delta
        snapshot = sentinel.CandidateSnapshot(
            candidate_id=trade_id, strategy_id=spec.strategy_id,
            underlying=underlying,
            margin_required_atomic=margin_micro,
            delta_candidate=delta, vega_candidate_micro_usdt=0,
            r_contract_atomic=r_contract_micro,
            instrument_class=instrument_class,
            underlying_notional_atomic=notional_micro,
            signal_key=signal_key, exchange=exchange)
        confidence = assessment.confidence if assessment is not None else 0
        return CandidateProposal(
            strategy_id=spec.strategy_id, regime_id=regime.regime_id,
            snapshot=snapshot, direct_parent=parent,
            trigger_names=tuple(trigger_names), signal_key=signal_key,
            entry_path=entry_path, confidence=confidence,
            expected_r=ratio,
            rank_score=confidence * 1000 + min(5000, int(ratio * 1000)),
            assessment_state=(assessment.state if assessment is not None
                              else ""))


def _inr_ticker_to_usdt(ticker: Any, rate_paise: int) -> Any:
    if rate_paise <= 0:
        return ticker
    def convert(value):
        if value is None:
            return None
        return max(1, int(Decimal(int(value)) * Decimal(100)
                         / Decimal(rate_paise)))
    return dataclasses.replace(
        ticker,
        mark_price_micro_usdt=convert(ticker.mark_price_micro_usdt),
        index_price_micro_usdt=convert(ticker.index_price_micro_usdt),
        best_bid_micro_usdt=convert(ticker.best_bid_micro_usdt),
        best_ask_micro_usdt=convert(ticker.best_ask_micro_usdt),
        turnover_24h_micro_usdt=convert(ticker.turnover_24h_micro_usdt),
        open_interest_micro_usdt=convert(ticker.open_interest_micro_usdt),
        quote_currency="USDT")


def _inr_book_to_paise(book: matcher.OrderBook) -> matcher.OrderBook:
    def convert(value):
        return max(1, int(value) // 10_000)
    return matcher.OrderBook(
        book.instrument_symbol,
        bids=tuple(matcher.BookLevel(convert(level.price_micro_usdt),
                                     level.size_contracts) for level in book.bids),
        asks=tuple(matcher.BookLevel(convert(level.price_micro_usdt),
                                     level.size_contracts) for level in book.asks))


def _paise_to_micro(paise: int, rate_paise: int) -> int:
    if rate_paise <= 0:
        return int(paise)
    return int((Decimal(paise) * Decimal(1_000_000)
                / Decimal(rate_paise)).quantize(Decimal("1")))


def _inr_book_to_usdt(book: matcher.OrderBook, rate_paise: int) -> matcher.OrderBook:
    if rate_paise <= 0:
        return book
    def convert(value):
        return max(1, int(Decimal(int(value)) * Decimal(100)
                         / Decimal(rate_paise)))
    return matcher.OrderBook(
        book.instrument_symbol,
        bids=tuple(matcher.BookLevel(convert(level.price_micro_usdt),
                                     level.size_contracts) for level in book.bids),
        asks=tuple(matcher.BookLevel(convert(level.price_micro_usdt),
                                     level.size_contracts) for level in book.asks))


def _quote_currency(row: sqlite3.Row) -> str:
    try:
        value = row[8]
    except (IndexError, TypeError):
        value = None
    return str(value or "USDT")


def _bar_stamp(view: Any, regime: regimes.RegimeEvaluation) -> str:
    """The closed bar that produced this candidate."""
    for attribute in ("last_bar", "candle_open_at"):
        value = getattr(view, attribute, None)
        if isinstance(value, str) and value:
            return value
    indicators = getattr(view, "indicators", None)
    if isinstance(indicators, Mapping):
        value = indicators.get("last_bar")
        if isinstance(value, str) and value:
            return value
    return "bars:{0}".format(getattr(regime, "bar_count", 0))


class ForwardExecutionPipeline:
    def __init__(self, db_conn: sqlite3.Connection,
                 sentinel_config: sentinel.SentinelConfig,
                 matcher_config: matcher.MatcherConfig,
                 proposal_provider: Optional[Callable[..., Sequence[CandidateProposal]]] = None,
                 tickers: Optional[Mapping[str, Any]] = None,
                 directions: Optional[Mapping[str, str]] = None,
                 planned_stop_micro_usdt: Optional[int] = None,
                 liquidity_config: Optional[LiquidityConfig] = None,
                 portfolio_provider: Optional[Callable[[], Optional[sentinel.PortfolioState]]] = None,
                 oracle_provider: Optional[Callable[[str], Optional[sentinel.OracleState]]] = None,
                 direct_config: Optional[direct.DirectConfig] = None) -> None:
        self.conn = db_conn
        self.sentinel_config = sentinel_config
        self.matcher_config = matcher_config
        self.direct_config = direct_config or direct.DirectConfig()
        self._provider = proposal_provider
        self._portfolio_provider = portfolio_provider
        self._oracle_provider = oracle_provider
        self._resolver = ForwardProposalResolver(
            db_conn, tickers, directions, planned_stop_micro_usdt,
            liquidity_config)

    def eligible_strategy_ids(self, regime_id: str) -> List[str]:
        """Structural eligibility only; diagnostics never reorder trades."""
        return eligible_strategy_ids(regime_id)

    def _refresh_portfolio(self) -> Optional[sentinel.PortfolioState]:
        if self._portfolio_provider is None:
            return None
        try:
            return self._portfolio_provider()
        except Exception as exc:
            logbook.log_exception(
                "pipeline", "portfolio provider failed", exc)
            return None

    def _refresh_oracle(self, underlying: str,
                        fallback: sentinel.OracleState,
                        exchange: str = "DELTA_INDIA"
                        ) -> Optional[sentinel.OracleState]:
        if self._oracle_provider is None:
            return fallback
        try:
            return self._oracle_provider(underlying, exchange)
        except TypeError:
            try:
                return self._oracle_provider(underlying)
            except Exception as exc:
                logbook.log_exception(
                    "pipeline", "oracle provider failed", exc,
                    {"underlying": underlying})
                return None
        except Exception as exc:
            logbook.log_exception(
                "pipeline", "oracle provider failed", exc,
                {"underlying": underlying})
            return None

    def _proposals(self, current_time, current_regime, order_books,
                   oracle_state, portfolio_state, eligible, market_views,
                   assessments, regime_by_underlying, underlying_filter):
        if self._provider is not None:
            return list(self._provider(
                current_time, current_regime, order_books, oracle_state,
                portfolio_state, eligible, market_views))
        self._resolver.current_time_utc = current_time
        return self._resolver.resolve_candidate_proposals(
            current_regime, order_books, oracle_state, eligible, market_views,
            assessments=assessments,
            regime_by_underlying=regime_by_underlying,
            underlying_filter=underlying_filter)

    def _record_opportunity(self, proposal: CandidateProposal, rank: int,
                            eligible: bool, reason: str,
                            current: dt.datetime) -> None:
        try:
            instrument = (proposal.parent_order.legs[0].instrument_symbol
                          if proposal.parent_order is not None
                          else proposal.direct_parent.leg.instrument_symbol)
            assessment = getattr(proposal, "assessment_state", "")
            self.conn.execute(
                "INSERT INTO opportunity_events (candidate_id, strategy_id,"
                " instrument_symbol, exchange, underlying, assessment_state,"
                " confidence, rank_score, eligible, reason, created_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (proposal.snapshot.candidate_id, proposal.strategy_id,
                 instrument, proposal.snapshot.exchange,
                 proposal.snapshot.underlying, assessment,
                 int(proposal.confidence), int(proposal.rank_score),
                 1 if eligible else 0, reason, _iso(current)))
        except sqlite3.Error:
            return

    def _execute(self, proposal: CandidateProposal):
        if proposal.parent_order is not None:
            result = matcher.execute_parent(
                self.conn, proposal.parent_order, self.matcher_config)
            return [
                {"instrument_symbol": fill.leg.instrument_symbol,
                 "quantity": fill.leg.quantity,
                 "fill_price_micro_usdt": fill.fill_price_micro_usdt}
                for fill in result.fills]
        result = direct.execute_direct(
            self.conn, proposal.direct_parent, self.direct_config)
        fill = result.fill
        return [{
            "instrument_symbol": fill.leg.instrument_symbol,
            "quantity": fill.leg.quantity,
            "fill_price_micro_usdt": fill.fill_price_micro_usdt}]

    def run_cycle(self, current_time_utc: dt.datetime,
                  current_regime: regimes.RegimeEvaluation,
                  order_books: Dict[str, matcher.OrderBook],
                  oracle_state: sentinel.OracleState,
                  portfolio_state: sentinel.PortfolioState,
                  market_views: Optional[Mapping[str, signals.MarketView]] = None,
                  assessments: Optional[Mapping[str, intelligence.DirectionalAssessment]] = None,
                  regime_by_underlying: Optional[Mapping[str, regimes.RegimeEvaluation]] = None,
                  underlying_filter: Optional[str] = None,
                  ) -> PipelineRunResult:
        current = _utc(current_time_utc, "current_time_utc")
        count = daily_trade_count(self.conn, current)
        regimes_map = dict(regime_by_underlying or {})
        if current_regime is not None and not regimes_map:
            regimes_map = {}
        regime_id = current_regime.regime_id if current_regime else None
        if regime_id is None and current_regime is not None:
            return PipelineRunResult(0, 0, count, count >= DAILY_CEILING,
                                     None, [], [])
        if regime_id is None and not any(
                item.regime_id for item in regimes_map.values()):
            return PipelineRunResult(0, 0, count, count >= DAILY_CEILING,
                                     None, [], [])
        if count >= DAILY_CEILING:
            return PipelineRunResult(0, 0, count, True, regime_id, [], [])
        if self._provider is None and not market_views:
            return PipelineRunResult(0, 0, count, False, regime_id, [], [{
                "candidate_id": "", "gate_id": "SYS",
                "reason": "MARKET_VIEW_UNAVAILABLE"}])
        eligible = self.eligible_strategy_ids(regime_id or "REG-03")
        try:
            proposals = self._proposals(
                current, current_regime, order_books, oracle_state,
                portfolio_state, eligible, market_views, assessments,
                regimes_map or None, underlying_filter)
        except Exception as exc:  # fail closed
            return PipelineRunResult(0, 0, count, False, regime_id, [], [{
                "candidate_id": "", "gate_id": "SYS",
                "reason": "PROPOSAL_RESOLUTION_FAILED: {0}".format(
                    type(exc).__name__)}])
        proposals = [p for p in proposals if isinstance(p, CandidateProposal)]
        proposals.sort(key=lambda p: (
            -p.rank_score, p.strategy_id, p.snapshot.exchange,
            p.snapshot.underlying, p.snapshot.candidate_id))
        executed = 0
        evaluated = 0
        dispatched: List[str] = []
        vetoed: List[Dict[str, Any]] = []
        triggered: List[Dict[str, Any]] = []
        executed_trades: List[Dict[str, Any]] = []
        rejected_contract = 0
        rejected_liquidity = 0
        rejected_sentinel = 0
        rejected_duplicate = 0
        if self._provider is None:
            for rejection in self._resolver.drain_rejections():
                vetoed.append(rejection)
                if rejection.get("kind") == "LIQUIDITY":
                    rejected_liquidity += 1
                    funnel.record(self.conn, funnel.REJECT_LIQUIDITY,
                                  str(rejection.get("reason") or
                                      rejection.get("gate_id")), moment=current)
                else:
                    rejected_contract += 1
                    funnel.record(self.conn, funnel.REJECT_CONTRACT,
                                  str(rejection.get("reason") or "CONTRACT"),
                                  moment=current)
                if rejection.get("reason") == "DUPLICATE_SIGNAL":
                    rejected_duplicate += 1
                    funnel.record(self.conn, funnel.REJECT_DUPLICATE,
                                  "DUPLICATE_SIGNAL", moment=current)
        funnel.record(self.conn, funnel.CANDIDATE,
                      str(len(proposals)), moment=current)
        for rank_index, proposal in enumerate(
                proposals[:MAX_PROPOSALS_PER_CYCLE]):
            self._record_opportunity(proposal, rank_index, eligible=True,
                                     reason="RANKED", current=current)
            try:
                proposal.validate()
            except PipelineError as exc:
                vetoed.append({
                    "candidate_id": proposal.snapshot.candidate_id,
                    "strategy_id": proposal.strategy_id,
                    "reason": str(exc), "gate_id": "SYS"})
                funnel.record(self.conn, funnel.REJECT_CONTRACT,
                              "INVALID_CANDIDATE:" + str(exc), moment=current)
                continue
            composite = "{0}:{1}".format(
                proposal.snapshot.exchange, proposal.snapshot.underlying)
            expected = (regimes_map.get(composite)
                        or regimes_map.get(proposal.snapshot.underlying))
            expected_id = expected.regime_id if expected is not None else regime_id
            if proposal.regime_id != expected_id:
                vetoed.append({
                    "candidate_id": proposal.snapshot.candidate_id,
                    "strategy_id": proposal.strategy_id,
                    "reason": "REGIME_MISMATCH", "gate_id": "SYS"})
                funnel.record(self.conn, funnel.REJECT_CONTRACT,
                              "REGIME_MISMATCH", moment=current)
                continue
            triggered.append({
                "candidate_id": proposal.snapshot.candidate_id,
                "strategy_id": proposal.strategy_id,
                "underlying": proposal.snapshot.underlying,
                "trigger_names": list(proposal.trigger_names),
                "entry_path": proposal.entry_path,
                "instrument_class": proposal.snapshot.instrument_class,
                "exchange": proposal.snapshot.exchange,
                "rank": rank_index,
                "confidence": proposal.confidence,
                "expected_r": str(proposal.expected_r),
            })
            # Revalidate against a portfolio built after every prior fill. A
            # stale snapshot can never approve a later candidate in the batch.
            current_portfolio = portfolio_state
            if self._portfolio_provider is not None:
                refreshed = self._refresh_portfolio()
                if refreshed is None:
                    funnel.record(self.conn, funnel.REJECT_STALE,
                                  "PORTFOLIO_UNAVAILABLE", moment=current)
                    vetoed.append({
                        "candidate_id": proposal.snapshot.candidate_id,
                        "strategy_id": proposal.strategy_id,
                        "gate_id": "SYS",
                        "reason": "STALE_PORTFOLIO_SNAPSHOT"})
                    break
                current_portfolio = refreshed
            current_oracle = self._refresh_oracle(
                proposal.snapshot.underlying, oracle_state,
                proposal.snapshot.exchange)
            if current_oracle is None:
                funnel.record(self.conn, funnel.REJECT_STALE,
                              "ORACLE_UNAVAILABLE", moment=current)
                vetoed.append({
                    "candidate_id": proposal.snapshot.candidate_id,
                    "strategy_id": proposal.strategy_id,
                    "gate_id": "SYS", "reason": "STALE_ORACLE"})
                continue
            evaluated += 1
            decision = sentinel.evaluate_and_record(
                self.conn, proposal.snapshot, current_portfolio, current_oracle,
                self.sentinel_config,
                self.matcher_config.cost_model_version)
            if not decision.authorized:
                self._record_opportunity(
                    proposal, rank_index, eligible=False,
                    reason=str(decision.reason), current=current)
                rejected_sentinel += 1
                vetoed.append({
                    "candidate_id": proposal.snapshot.candidate_id,
                    "strategy_id": proposal.strategy_id,
                    "gate_id": decision.gate_id, "reason": decision.reason})
                funnel.record(self.conn, funnel.REJECT_SENTINEL,
                              str(decision.reason), moment=current)
                continue
            try:
                fills = self._execute(proposal)
            except Exception as exc:  # atomic execution rolls itself back
                reason = "EXECUTION_FAILED: {0}".format(type(exc).__name__)
                vetoed.append({
                    "candidate_id": proposal.snapshot.candidate_id,
                    "strategy_id": proposal.strategy_id,
                    "gate_id": "SYS", "reason": reason})
                try:
                    sentinel.record_decision(
                        self.conn,
                        sentinel.SentinelDecision(
                            False, "SYS", reason,
                            {"candidate_id": proposal.snapshot.candidate_id}),
                        proposal.snapshot.candidate_id,
                        self.matcher_config.cost_model_version)
                except Exception as exc:
                    logbook.log_exception(
                        "sentinel", "SYS veto audit write failed", exc,
                        {"candidate_id": proposal.snapshot.candidate_id})
                continue
            for fill in fills:
                executed_trades.append({
                    "candidate_id": proposal.snapshot.candidate_id,
                    "strategy_id": proposal.strategy_id,
                    "instrument_symbol": fill["instrument_symbol"],
                    "quantity": fill["quantity"],
                    "fill_price_micro_usdt": fill["fill_price_micro_usdt"],
                    "instrument_class": proposal.snapshot.instrument_class,
                })
            executed += 1
            count += 1
            dispatched.append(proposal.snapshot.candidate_id)
            funnel.record(self.conn, funnel.ENTRY,
                          proposal.snapshot.instrument_class, moment=current)
            if count >= DAILY_CEILING:
                break
        return PipelineRunResult(
            trades_executed=executed, trades_evaluated=evaluated,
            daily_trade_count=count, ceiling_reached=count >= DAILY_CEILING,
            regime_id=regime_id, dispatched_candidates=dispatched,
            vetoed_candidates=vetoed,
            triggered_candidates=triggered, executed_trades=executed_trades,
            rejected_contract=rejected_contract,
            rejected_liquidity=rejected_liquidity,
            rejected_sentinel=rejected_sentinel,
            rejected_duplicate=rejected_duplicate,
            funnel=funnel.snapshot(self.conn, current),
            assessment_states={
                key: value.state for key, value in (assessments or {}).items()})


__all__ = [
    "UTC", "DAILY_CEILING", "MAX_PROPOSALS_PER_CYCLE", "PipelineError",
    "SETTLEMENT_BUFFER", "LiquidityConfig", "LiquidityGate",
    "LiquidityVerdict", "CandidateProposal", "PipelineRunResult",
    "daily_trade_count", "eligible_strategy_ids", "signal_key_for",
    "trade_id_for", "ForwardProposalResolver", "ForwardExecutionPipeline",
]
