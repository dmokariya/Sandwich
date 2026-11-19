"""Forward candidate resolution and 50-trade dispatch pipeline.

The pipeline is deterministic and structural: it scans the frozen strategy
registry, the validated instrument cache, public L2 books and ticker Greeks.
It contains no retrospective fitting or predictive indicator fit. Missing Greeks, IV,
books or variant direction fail closed by skipping the proposal.
"""
from __future__ import annotations

import datetime as dt
import json
import math
import sqlite3
import statistics
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from app.domain import regimes, sentinel, strategies, triggers
from app.domain import signals
from app.engine import matcher

UTC = dt.timezone.utc
DAILY_CEILING = 50
MAX_PROPOSALS_PER_CYCLE = 200
# Number of adjacent strikes examined on each side of ATM when deriving the
# tradable strike-width unit. Venue ladders widen in the wings and may insert
# half-step strikes, so the width must come from the money, not the tail.
ATM_WIDTH_WINDOW = 5


class PipelineError(ValueError):
    """Invalid pipeline input or dispatch state."""


@dataclass(frozen=True)
class CandidateProposal:
    """One structurally eligible candidate.

    Experience score, win rate, sample size, variance and LCB are deliberately
    absent: they are observational diagnostics, never dispatch inputs.
    """
    strategy_id: str
    regime_id: str
    snapshot: sentinel.CandidateSnapshot
    parent_order: matcher.ParentOrder
    trigger_names: Tuple[str, ...] = ()

    def validate(self) -> None:
        if self.snapshot.strategy_id != self.strategy_id:
            raise PipelineError("snapshot strategy mismatch")
        if self.parent_order.strategy_id != self.strategy_id:
            raise PipelineError("parent strategy mismatch")
        if self.snapshot.candidate_id != self.parent_order.parent_trade_id:
            raise PipelineError("candidate/parent ids differ")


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


def _utc(value: dt.datetime, field: str) -> dt.datetime:
    if not isinstance(value, dt.datetime):
        raise PipelineError("{0} must be a datetime".format(field))
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _iso(value: dt.datetime) -> str:
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def daily_trade_count(conn: sqlite3.Connection,
                      current_time_utc: dt.datetime) -> int:
    current = _utc(current_time_utc, "current_time_utc")
    start = current.replace(hour=0, minute=0, second=0, microsecond=0)
    end = start + dt.timedelta(days=1)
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

    It matches regime eligibility and real instrument/book availability. It has
    no RSI/MACD signal-entry logic. Greeks come from public ticker fields or
    BSM using the ticker IV; missing required data means the proposal is skipped.
    """

    def __init__(self, conn: sqlite3.Connection,
                 tickers: Optional[Mapping[str, Any]] = None,
                 directions: Optional[Mapping[str, str]] = None,
                 planned_stop_micro_usdt: Optional[int] = None) -> None:
        self.conn = conn
        self.tickers = tickers if tickers is not None else {}
        self.directions = dict(directions or {})
        self.planned_stop_micro_usdt = planned_stop_micro_usdt
        self.current_time_utc: Optional[dt.datetime] = None

    def _instruments(self, now: dt.datetime):
        rows = self.conn.execute(
            "SELECT instrument_symbol, underlying, instrument_type,"
            " strike_price_micro_usdt, lot_size, contract_multiplier, expiry_at"
            " FROM instruments WHERE is_active=1 AND expiry_at IS NOT NULL"
            " AND expiry_at > ? ORDER BY underlying, expiry_at,"
            " strike_price_micro_usdt",
            (_iso(now),)).fetchall()
        grouped: Dict[str, List[sqlite3.Row]] = {}
        for row in rows:
            grouped.setdefault(row[1], []).append(row)
        return grouped

    def _expiry(self, rows: Sequence[sqlite3.Row], current: dt.datetime,
                kind: str) -> Optional[str]:
        expiries = sorted({row[6] for row in rows})
        if not expiries:
            return None
        if kind == "FAR":
            return expiries[1] if len(expiries) > 1 else None
        return expiries[0]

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
            vega_usdt = (s * math.sqrt(t) * normal.pdf(d1) * 0.01
                         * (multiplier_e8 / 100_000_000.0))
            return Decimal(str(delta)), int(round(vega_usdt * 1_000_000))
        except (ValueError, ZeroDivisionError):
            return None, None

    def _premium(self, price: int, quantity: int, multiplier_e8: int) -> int:
        return (price * quantity * multiplier_e8 + 99_999_999) // 100_000_000

    def resolve_candidate_proposals(
            self,
            current_regime: regimes.RegimeEvaluation,
            order_books: Mapping[str, matcher.OrderBook],
            oracle_state: sentinel.OracleState,
            eligible_ids: List[str],
            market_views: Optional[Mapping[str, signals.MarketView]] = None,
    ) -> List[CandidateProposal]:
        if current_regime is None or current_regime.regime_id is None:
            return []
        if not market_views:
            return []
        now = self.current_time_utc or dt.datetime.now(UTC)
        now = _utc(now, "current_time_utc")
        grouped = self._instruments(now)
        proposals: List[CandidateProposal] = []
        for strategy_id in eligible_ids:
            try:
                spec = strategies.get_strategy(strategy_id)
            except strategies.StrategyError:
                continue
            if current_regime.regime_id not in spec.eligible_regimes:
                continue
            trigger = triggers.trigger_for(strategy_id)
            if trigger is None:
                continue
            direction_override = self.directions.get(strategy_id)
            for underlying, rows in grouped.items():
                market_view = market_views.get(underlying)
                if market_view is None or not trigger.triggered(market_view):
                    continue
                direction = direction_override
                if spec.variants and not direction:
                    direction = (trigger.direction_for(market_view)
                                 if trigger.direction_for is not None else None)
                if spec.variants and not direction:
                    continue
                try:
                    resolved = spec.resolve(direction)
                except strategies.StrategyError:
                    continue
                proposal = self._resolve_one(
                    spec, resolved, underlying, rows, order_books,
                    oracle_state, current_regime, now, trigger.names)
                if proposal is not None:
                    proposals.append(proposal)
        return proposals

    def _quote_book(self, ticker: Any) -> Optional[matcher.OrderBook]:
        """One-level fallback from public ticker quotes when L2 is absent.

        Depth matching always prefers the WebSocket ``l2_updates`` book. This
        fallback is deliberately thin: the matcher applies the illiquidity step
        to any quantity beyond the single quoted level.
        """
        bid = ticker.best_bid_micro_usdt
        ask = ticker.best_ask_micro_usdt
        if not bid or not ask or ask <= bid:
            return None
        return matcher.OrderBook(
            ticker.symbol,
            bids=(matcher.BookLevel(bid, 1),),
            asks=(matcher.BookLevel(ask, 1),))

    def _resolve_one(self, spec, resolved, underlying, rows, order_books,
                     oracle_state, current_regime, now, trigger_names=()):
        expiries = {}
        for leg in resolved.legs:
            expiry = self._expiry(rows, now, leg.expiry)
            if expiry is None:
                return None
            expiries[leg.expiry] = expiry
        chosen = next(iter(expiries.values()))
        base_rows = [row for row in rows if row[6] == chosen]
        if not base_rows:
            return None
        strikes = sorted({row[3] for row in base_rows})
        if len(strikes) < 2:
            return None
        spot = oracle_state.index_price_micro_usdt
        for row in base_rows:
            ticker = self.tickers.get(row[0])
            if ticker is not None and ticker.index_price_micro_usdt:
                spot = ticker.index_price_micro_usdt
                break
        atm_index = min(range(len(strikes)),
                        key=lambda index: abs(strikes[index] - spot))
        atm = strikes[atm_index]
        width = atm_strike_width(strikes, atm_index)
        if width <= 0:
            return None
        by_key = {(row[6], row[2], row[3]): row for row in rows}
        legs = []
        leg_meta = []
        for leg in resolved.legs:
            expiry = expiries[leg.expiry]
            strike = atm + leg.strike_offset_w * width
            row = by_key.get((expiry, leg.option_type, strike))
            if row is None:
                return None
            symbol = row[0]
            ticker = self.tickers.get(symbol)
            if ticker is None:
                return None
            book = order_books.get(symbol)
            if book is None:
                book = self._quote_book(ticker)
            if book is None:
                return None
            try:
                book.validate()
                multiplier_e8 = int(row[5])
                lot_size = int(row[4])
                if multiplier_e8 <= 0 or lot_size <= 0:
                    return None
                order_leg = matcher.OrderLeg(
                    instrument_symbol=symbol, underlying=underlying,
                    option_type=leg.option_type, side=(
                        "BUY" if leg.side == "LONG" else "SELL"),
                    quantity=leg.ratio, contract_multiplier_e8=multiplier_e8,
                    strike_price_micro_usdt=strike, lot_size=lot_size,
                    book=book, ltp_micro_usdt=ticker.mark_price_micro_usdt,
                    underlying_mark_micro_usdt=ticker.index_price_micro_usdt,
                    expiry_at=expiry)
                legs.append(order_leg)
                leg_meta.append((order_leg, dt.datetime.fromisoformat(
                    expiry.replace("Z", "+00:00"))))
            except (matcher.MatcherError, TypeError, ValueError):
                return None
        parent_id = "{0}:{1}:{2}:{3}".format(
            spec.strategy_id, underlying, resolved.direction or "SAME", chosen)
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
            stop = self.planned_stop_micro_usdt or lmax
            if stop <= 0 or stop > lmax:
                return None
            bounds = strategies.risk_bounds(spec, strategies.RiskInputs(
                premium_atomic=buy, net_debit_atomic=net_debit,
                net_credit_atomic=net_credit, width_atomic=width_atomic,
                friction_atomic=0, planned_stop_atomic=stop, lots=1))
        except strategies.StrategyError:
            return None

        parent = matcher.ParentOrder(
            parent_trade_id=parent_id, strategy_id=spec.strategy_id,
            regime_id=current_regime.regime_id, settlement_currency="USDT",
            legs=tuple(legs),
            margin_required_micro_usdt=bounds.r_contract_atomic,
            r_contract_micro_usdt=bounds.r_contract_atomic,
            r_plan_micro_usdt=stop)
        try:
            parent.validate()
        except matcher.MatcherError:
            return None

        delta = Decimal(0)
        vega = 0
        for leg, expiry in leg_meta:
            ticker = self.tickers[leg.instrument_symbol]
            leg_delta, leg_vega = self._bsm(
                ticker, ticker.index_price_micro_usdt,
                leg.strike_price_micro_usdt, expiry, now,
                leg.option_type, leg.contract_multiplier_e8)
            if leg_delta is None or leg_vega is None:
                return None
            sign = 1 if leg.side == "BUY" else -1
            delta += sign * sentinel.normalize_delta(
                leg_delta, leg.quantity, leg.contract_multiplier_e8)
            vega += sign * leg_vega
        snapshot = sentinel.CandidateSnapshot(
            candidate_id=parent_id, strategy_id=spec.strategy_id,
            underlying=underlying,
            margin_required_atomic=bounds.r_contract_atomic,
            delta_candidate=delta,
            vega_candidate_micro_usdt=vega,
            r_contract_atomic=bounds.r_contract_atomic)
        return CandidateProposal(
            strategy_id=spec.strategy_id, regime_id=current_regime.regime_id,
            snapshot=snapshot, parent_order=parent,
            trigger_names=tuple(trigger_names))


class ForwardExecutionPipeline:
    def __init__(self, db_conn: sqlite3.Connection,
                 sentinel_config: sentinel.SentinelConfig,
                 matcher_config: matcher.MatcherConfig,
                 proposal_provider: Optional[Callable[..., Sequence[CandidateProposal]]] = None,
                 tickers: Optional[Mapping[str, Any]] = None,
                 directions: Optional[Mapping[str, str]] = None,
                 planned_stop_micro_usdt: Optional[int] = None) -> None:
        self.conn = db_conn
        self.sentinel_config = sentinel_config
        self.matcher_config = matcher_config
        self._provider = proposal_provider
        self._resolver = ForwardProposalResolver(
            db_conn, tickers, directions, planned_stop_micro_usdt)

    def eligible_strategy_ids(self, regime_id: str) -> List[str]:
        """Structural eligibility only; diagnostics never reorder trades."""
        return eligible_strategy_ids(regime_id)

    def _proposals(self, current_time, current_regime, order_books,
                   oracle_state, portfolio_state, eligible, market_views):
        if self._provider is not None:
            return list(self._provider(
                current_time, current_regime, order_books, oracle_state,
                portfolio_state, eligible))
        self._resolver.current_time_utc = current_time
        return self._resolver.resolve_candidate_proposals(
            current_regime, order_books, oracle_state, eligible, market_views)

    def run_cycle(self, current_time_utc: dt.datetime,
                  current_regime: regimes.RegimeEvaluation,
                  order_books: Dict[str, matcher.OrderBook],
                  oracle_state: sentinel.OracleState,
                  portfolio_state: sentinel.PortfolioState,
                  market_views: Optional[Mapping[str, signals.MarketView]] = None
                  ) -> PipelineRunResult:
        current = _utc(current_time_utc, "current_time_utc")
        count = daily_trade_count(self.conn, current)
        regime_id = current_regime.regime_id if current_regime else None
        if regime_id is None:
            return PipelineRunResult(0, 0, count, count >= DAILY_CEILING,
                                     None, [], [])
        if count >= DAILY_CEILING:
            return PipelineRunResult(0, 0, count, True, regime_id, [], [])
        if self._provider is None and not market_views:
            return PipelineRunResult(0, 0, count, False, regime_id, [], [{
                "candidate_id": "", "gate_id": "SYS",
                "reason": "MARKET_VIEW_UNAVAILABLE"}])
        eligible = self.eligible_strategy_ids(regime_id)
        try:
            proposals = self._proposals(
                current, current_regime, order_books, oracle_state,
                portfolio_state, eligible, market_views)
        except Exception as exc:  # fail closed
            return PipelineRunResult(0, 0, count, False, regime_id, [], [{
                "candidate_id": "", "gate_id": "SYS",
                "reason": "PROPOSAL_RESOLUTION_FAILED: {0}".format(
                    type(exc).__name__)}])
        proposals = [p for p in proposals if isinstance(p, CandidateProposal)]
        # Deterministic structural order: strategy id, then underlying.
        proposals.sort(key=lambda p: (p.strategy_id, p.snapshot.underlying))
        executed = 0
        evaluated = 0
        dispatched: List[str] = []
        vetoed: List[Dict[str, Any]] = []
        triggered: List[Dict[str, Any]] = []
        executed_trades: List[Dict[str, Any]] = []
        for proposal in proposals[:MAX_PROPOSALS_PER_CYCLE]:
            try:
                proposal.validate()
            except PipelineError as exc:
                vetoed.append({
                    "candidate_id": proposal.snapshot.candidate_id,
                    "strategy_id": proposal.strategy_id,
                    "reason": str(exc), "gate_id": "SYS"})
                continue
            if proposal.regime_id != regime_id:
                vetoed.append({
                    "candidate_id": proposal.snapshot.candidate_id,
                    "strategy_id": proposal.strategy_id,
                    "reason": "REGIME_MISMATCH", "gate_id": "SYS"})
                continue
            triggered.append({
                "candidate_id": proposal.snapshot.candidate_id,
                "strategy_id": proposal.strategy_id,
                "underlying": proposal.snapshot.underlying,
                "trigger_names": list(proposal.trigger_names),
            })
            evaluated += 1
            decision = sentinel.evaluate_and_record(
                self.conn, proposal.snapshot, portfolio_state, oracle_state,
                self.sentinel_config)
            if not decision.authorized:
                vetoed.append({
                    "candidate_id": proposal.snapshot.candidate_id,
                    "strategy_id": proposal.strategy_id,
                    "gate_id": decision.gate_id, "reason": decision.reason})
                continue
            try:
                filled = matcher.execute_parent(
                    self.conn, proposal.parent_order, self.matcher_config)
            except Exception as exc:  # matcher rolls its own transaction back
                reason = "MATCHER_FAILED: {0}".format(type(exc).__name__)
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
                except Exception:
                    pass
                continue
            for fill in filled.fills:
                executed_trades.append({
                    "candidate_id": proposal.snapshot.candidate_id,
                    "strategy_id": proposal.strategy_id,
                    "instrument_symbol": fill.leg.instrument_symbol,
                    "quantity": fill.leg.quantity,
                    "fill_price_micro_usdt": fill.fill_price_micro_usdt,
                })
            executed += 1
            count += 1
            dispatched.append(proposal.snapshot.candidate_id)
            if count >= DAILY_CEILING:
                break
        return PipelineRunResult(
            trades_executed=executed, trades_evaluated=evaluated,
            daily_trade_count=count, ceiling_reached=count >= DAILY_CEILING,
            regime_id=regime_id, dispatched_candidates=dispatched,
            vetoed_candidates=vetoed,
            triggered_candidates=triggered, executed_trades=executed_trades)


__all__ = [
    "UTC", "DAILY_CEILING", "MAX_PROPOSALS_PER_CYCLE", "PipelineError",
    "CandidateProposal", "PipelineRunResult", "daily_trade_count",
    "eligible_strategy_ids", "ForwardProposalResolver",
    "ForwardExecutionPipeline",
]
