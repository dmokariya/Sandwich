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
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from app.domain import regimes, sentinel, strategies
from app.engine import matcher, scorecard

UTC = dt.timezone.utc
DAILY_CEILING = 50
MAX_PROPOSALS_PER_CYCLE = 200


class PipelineError(ValueError):
    """Invalid pipeline input or dispatch state."""


@dataclass(frozen=True)
class CandidateProposal:
    strategy_id: str
    regime_id: str
    tier: int
    priority_score: int
    snapshot: sentinel.CandidateSnapshot
    parent_order: matcher.ParentOrder

    def validate(self) -> None:
        if self.tier not in (1, 2, 3):
            raise PipelineError("candidate tier must be 1, 2 or 3")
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


def bucket_priority(conn: sqlite3.Connection, strategy_id: str,
                    regime_id: str) -> Tuple[int, int, int, Optional[Decimal]]:
    row = conn.execute(
        "SELECT experience_score FROM strategy_regime_matrix"
        " WHERE strategy_id=? AND regime_id=?",
        (strategy_id, regime_id)).fetchone()
    if row is None:
        raise PipelineError("bucket missing")
    score = int(row[0])
    diag = scorecard.diagnostics_for(conn, strategy_id, regime_id)
    lcb = diag.lcb_95
    if score > 0 and diag.n >= 5 and lcb is not None and lcb > 0:
        return 1, score, diag.n, lcb
    if score < 0 or (diag.n >= 5 and (lcb is None or lcb <= 0)):
        return 3, score, diag.n, lcb
    return 2, score, diag.n, lcb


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
            prioritized_strategy_ids: List[str],
    ) -> List[CandidateProposal]:
        if current_regime is None or current_regime.regime_id is None:
            return []
        now = self.current_time_utc or dt.datetime.now(UTC)
        now = _utc(now, "current_time_utc")
        grouped = self._instruments(now)
        proposals: List[CandidateProposal] = []
        for strategy_id in prioritized_strategy_ids:
            try:
                spec = strategies.get_strategy(strategy_id)
            except strategies.StrategyError:
                continue
            if current_regime.regime_id not in spec.eligible_regimes:
                continue
            direction = self.directions.get(strategy_id)
            if spec.variants and not direction:
                continue
            try:
                resolved = spec.resolve(direction)
                tier, score, _, _ = bucket_priority(
                    self.conn, strategy_id, current_regime.regime_id)
            except (strategies.StrategyError, PipelineError):
                continue
            for underlying, rows in grouped.items():
                proposal = self._resolve_one(
                    spec, resolved, underlying, rows, order_books,
                    oracle_state, current_regime, tier, score, now)
                if proposal is not None:
                    proposals.append(proposal)
        return proposals

    def _resolve_one(self, spec, resolved, underlying, rows, order_books,
                     oracle_state, current_regime, tier, score, now):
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
        atm = min(strikes, key=lambda value: abs(value - spot))
        width = min(b - a for a, b in zip(strikes, strikes[1:]) if b > a)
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
            book = order_books.get(symbol)
            ticker = self.tickers.get(symbol)
            if book is None or ticker is None:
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
                    quantity=1, contract_multiplier_e8=multiplier_e8,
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
            1, leg.contract_multiplier_e8)
            for leg in legs if leg.side == "BUY")
        sell = sum(self._premium(
            max(level.price_micro_usdt for level in leg.book.bids),
            1, leg.contract_multiplier_e8)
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
            r_contract_micro_usdt=bounds.r_contract_atomic)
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
            delta += sign * leg_delta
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
            tier=tier, priority_score=score, snapshot=snapshot,
            parent_order=parent)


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

    def prioritized_strategy_ids(self, regime_id: str) -> List[str]:
        ranked = []
        for spec in strategies.STRATEGIES:
            if regime_id not in spec.eligible_regimes:
                continue
            try:
                tier, score, _, _ = bucket_priority(
                    self.conn, spec.strategy_id, regime_id)
            except PipelineError:
                continue
            ranked.append((tier, -score, spec.strategy_id))
        return [item[2] for item in sorted(ranked)]

    def _proposals(self, current_time, current_regime, order_books,
                   oracle_state, portfolio_state, prioritized):
        if self._provider is not None:
            return list(self._provider(
                current_time, current_regime, order_books, oracle_state,
                portfolio_state, prioritized))
        self._resolver.current_time_utc = current_time
        return self._resolver.resolve_candidate_proposals(
            current_regime, order_books, oracle_state, prioritized)

    def run_cycle(self, current_time_utc: dt.datetime,
                  current_regime: regimes.RegimeEvaluation,
                  order_books: Dict[str, matcher.OrderBook],
                  oracle_state: sentinel.OracleState,
                  portfolio_state: sentinel.PortfolioState) -> PipelineRunResult:
        current = _utc(current_time_utc, "current_time_utc")
        count = daily_trade_count(self.conn, current)
        regime_id = current_regime.regime_id if current_regime else None
        if regime_id is None:
            return PipelineRunResult(0, 0, count, count >= DAILY_CEILING,
                                     None, [], [])
        if count >= DAILY_CEILING:
            return PipelineRunResult(0, 0, count, True, regime_id, [], [])
        prioritized = self.prioritized_strategy_ids(regime_id)
        try:
            proposals = self._proposals(
                current, current_regime, order_books, oracle_state,
                portfolio_state, prioritized)
        except Exception as exc:  # fail closed
            return PipelineRunResult(0, 0, count, False, regime_id, [], [{
                "candidate_id": "", "gate_id": "SYS",
                "reason": "PROPOSAL_RESOLUTION_FAILED: {0}".format(
                    type(exc).__name__)}])
        proposals = [p for p in proposals if isinstance(p, CandidateProposal)]
        proposals.sort(key=lambda p: (p.tier, -p.priority_score, p.strategy_id))
        executed = 0
        evaluated = 0
        dispatched: List[str] = []
        vetoed: List[Dict[str, Any]] = []
        for proposal in proposals[:MAX_PROPOSALS_PER_CYCLE]:
            try:
                proposal.validate()
            except PipelineError as exc:
                vetoed.append({"candidate_id": proposal.snapshot.candidate_id,
                               "reason": str(exc), "gate_id": "SYS"})
                continue
            if proposal.regime_id != regime_id:
                vetoed.append({"candidate_id": proposal.snapshot.candidate_id,
                               "reason": "REGIME_MISMATCH", "gate_id": "SYS"})
                continue
            evaluated += 1
            decision = sentinel.evaluate_and_record(
                self.conn, proposal.snapshot, portfolio_state, oracle_state,
                self.sentinel_config)
            if not decision.authorized:
                vetoed.append({
                    "candidate_id": proposal.snapshot.candidate_id,
                    "gate_id": decision.gate_id, "reason": decision.reason})
                continue
            try:
                matcher.execute_parent(
                    self.conn, proposal.parent_order, self.matcher_config)
            except Exception as exc:  # matcher rolls its own transaction back
                reason = "MATCHER_FAILED: {0}".format(type(exc).__name__)
                vetoed.append({
                    "candidate_id": proposal.snapshot.candidate_id,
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
            executed += 1
            count += 1
            dispatched.append(proposal.snapshot.candidate_id)
            if count >= DAILY_CEILING:
                break
        return PipelineRunResult(
            trades_executed=executed, trades_evaluated=evaluated,
            daily_trade_count=count, ceiling_reached=count >= DAILY_CEILING,
            regime_id=regime_id, dispatched_candidates=dispatched,
            vetoed_candidates=vetoed)


__all__ = [
    "UTC", "DAILY_CEILING", "MAX_PROPOSALS_PER_CYCLE", "PipelineError",
    "CandidateProposal", "PipelineRunResult", "daily_trade_count",
    "bucket_priority", "ForwardProposalResolver", "ForwardExecutionPipeline",
]
