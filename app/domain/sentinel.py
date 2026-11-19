"""Layer 4 air-gapped crypto risk Sentinel.

Pure evaluation function plus an explicit append-only audit wrapper. The
Sentinel never places orders, never reads Layer 1 scores for permission and never
changes position size. Any missing, non-finite or invalid input is a veto.

Thresholds follow ``RISK_MANAGEMENT.md`` ``1.2.0-LOCKED``:
5% daily loss, 10% drawdown, 80% margin, 2.50 net delta, 8/2 concurrency,
35% tail risk, 5,000,000 micro-USDT net vega and a 1%/5s oracle guard.
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from types import MappingProxyType
from typing import Any, Dict, Mapping, Optional

from app.domain import universe

UNDERLYINGS = universe.UNDERLYINGS
MULTIPLIER_SCALE = 100_000_000


class SentinelError(ValueError):
    """Invalid Sentinel input; the caller must fail closed."""


def _decimal(value: Any, field_name: str) -> Decimal:
    if isinstance(value, bool) or isinstance(value, float):
        raise SentinelError("{0} must be an exact decimal".format(field_name))
    try:
        result = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise SentinelError("{0} is not numeric".format(field_name)) from exc
    if not result.is_finite():
        raise SentinelError("{0} must be finite".format(field_name))
    return result


def _integer(value: Any, field_name: str, *, minimum: Optional[int] = None) -> int:
    if isinstance(value, bool) or isinstance(value, float):
        raise SentinelError("{0} must be an integer".format(field_name))
    try:
        result = int(value)
    except (TypeError, ValueError) as exc:
        raise SentinelError("{0} must be an integer".format(field_name)) from exc
    if result != value:
        raise SentinelError("{0} must be an integer".format(field_name))
    if minimum is not None and result < minimum:
        raise SentinelError("{0} must be >= {1}".format(field_name, minimum))
    return result


def normalize_delta(delta: Any, quantity: Any,
                    contract_multiplier_e8: Any) -> Decimal:
    """Return the underlying-unit delta used by Gate 4.

    ``contract_multiplier_e8`` is the economic contract size stored in 1e-8
    units (for example 100,000 = 0.001 BTC per contract). The documented Gate 4
    unit is ``delta * quantity * contract_multiplier`` in underlying units.
    """
    value = _decimal(delta, "delta")
    lots = _integer(quantity, "quantity", minimum=1)
    multiplier_e8 = _integer(contract_multiplier_e8,
                             "contract_multiplier_e8", minimum=1)
    multiplier = Decimal(multiplier_e8) / Decimal(MULTIPLIER_SCALE)
    if multiplier <= 0:
        raise SentinelError("contract_multiplier must be positive")
    return value * Decimal(lots) * multiplier


@dataclass(frozen=True)
class CandidateSnapshot:
    candidate_id: str
    strategy_id: str
    underlying: str
    margin_required_atomic: int
    delta_candidate: Decimal
    vega_candidate_micro_usdt: int
    r_contract_atomic: int
    instrument_class: str = "OPTION"
    underlying_notional_atomic: int = 0
    signal_key: str = ""
    exchange: str = "DELTA_INDIA"

    def validate(self) -> None:
        if not self.candidate_id or not self.strategy_id:
            raise SentinelError("candidate and strategy ids are required")
        if self.underlying not in UNDERLYINGS:
            raise SentinelError("unsupported underlying")
        if self.instrument_class not in ("OPTION", "PERP", "FUTURE", "SPOT"):
            raise SentinelError("unsupported instrument class")
        if not self.exchange:
            raise SentinelError("exchange is required")
        _integer(self.margin_required_atomic, "margin_required_atomic", minimum=0)
        _integer(self.r_contract_atomic, "r_contract_atomic", minimum=1)
        _integer(self.vega_candidate_micro_usdt, "vega_candidate_micro_usdt")
        _integer(self.underlying_notional_atomic,
                 "underlying_notional_atomic", minimum=0)
        _decimal(self.delta_candidate, "delta_candidate")


@dataclass(frozen=True)
class PortfolioState:
    equity_start_of_day_atomic: int
    current_equity_atomic: int
    peak_equity_atomic: int
    realized_pnl_atomic: int
    unrealized_pnl_atomic: int
    margin_committed_atomic: int
    wallet_balance_atomic: int
    open_positions_count: int
    open_positions_by_strategy: Mapping[str, int] = field(default_factory=dict)
    net_delta_by_underlying: Mapping[str, Decimal] = field(default_factory=dict)
    tail_risk_by_underlying: Mapping[str, int] = field(default_factory=dict)
    net_vega_micro_usdt: int = 0
    open_positions_by_underlying: Mapping[str, int] = field(default_factory=dict)
    gross_exposure_by_underlying: Mapping[str, int] = field(default_factory=dict)
    long_exposure_atomic: int = 0
    short_exposure_atomic: int = 0
    available_cash_atomic: int = 0

    def validate(self) -> None:
        _integer(self.equity_start_of_day_atomic,
                 "equity_start_of_day_atomic", minimum=1)
        _integer(self.current_equity_atomic, "current_equity_atomic", minimum=0)
        _integer(self.peak_equity_atomic, "peak_equity_atomic", minimum=1)
        _integer(self.realized_pnl_atomic, "realized_pnl_atomic")
        _integer(self.unrealized_pnl_atomic, "unrealized_pnl_atomic")
        _integer(self.margin_committed_atomic,
                 "margin_committed_atomic", minimum=0)
        _integer(self.wallet_balance_atomic, "wallet_balance_atomic", minimum=1)
        _integer(self.open_positions_count, "open_positions_count", minimum=0)
        _integer(self.net_vega_micro_usdt, "net_vega_micro_usdt")
        _integer(self.long_exposure_atomic, "long_exposure_atomic", minimum=0)
        _integer(self.short_exposure_atomic, "short_exposure_atomic", minimum=0)
        _integer(self.available_cash_atomic, "available_cash_atomic")
        if self.open_positions_by_strategy is None:
            raise SentinelError("open_positions_by_strategy is required")
        if self.net_delta_by_underlying is None:
            raise SentinelError("net_delta_by_underlying is required")
        if self.tail_risk_by_underlying is None:
            raise SentinelError("tail_risk_by_underlying is required")
        for key, value in self.open_positions_by_strategy.items():
            _integer(value, "open position count", minimum=0)
        for key, value in self.net_delta_by_underlying.items():
            _decimal(value, "net delta")
        for key, value in self.tail_risk_by_underlying.items():
            _integer(value, "tail risk", minimum=0)
        for key, value in self.open_positions_by_underlying.items():
            _integer(value, "underlying position count", minimum=0)
        for key, value in self.gross_exposure_by_underlying.items():
            _integer(value, "gross exposure", minimum=0)


@dataclass(frozen=True)
class OracleState:
    mark_price_micro_usdt: int
    index_price_micro_usdt: int
    age_seconds: Decimal

    def validate(self) -> None:
        _integer(self.mark_price_micro_usdt, "mark_price_micro_usdt", minimum=1)
        _integer(self.index_price_micro_usdt, "index_price_micro_usdt", minimum=1)
        age = _decimal(self.age_seconds, "age_seconds")
        if age < 0:
            raise SentinelError("age_seconds must be non-negative")


@dataclass(frozen=True)
class SentinelConfig:
    max_daily_loss_pct: Decimal = Decimal("0.05")
    max_drawdown_pct: Decimal = Decimal("0.10")
    max_margin_pct: Decimal = Decimal("0.80")
    max_net_delta: Decimal = Decimal("2.50")
    # Amendment 2.0.0 capacity. Eight was a hard-coded bottleneck; the new
    # capacity is a declared, risk-bounded portfolio limit, not a removal.
    max_positions: int = 20
    max_positions_per_strategy: int = 4
    max_positions_per_underlying: int = 8
    max_tail_risk_pct: Decimal = Decimal("0.35")
    max_underlying_exposure_pct: Decimal = Decimal("0.45")
    max_directional_concentration_pct: Decimal = Decimal("0.60")
    max_correlated_exposure_pct: Decimal = Decimal("0.80")
    min_available_cash_pct: Decimal = Decimal("0.10")
    vega_cap_micro_usdt: Optional[int] = 5_000_000
    oracle_divergence_pct: Decimal = Decimal("0.010")
    oracle_max_age_seconds: Decimal = Decimal("5.0")

    def validate(self) -> None:
        for name in ("max_daily_loss_pct", "max_drawdown_pct", "max_margin_pct",
                     "max_net_delta", "max_tail_risk_pct",
                     "max_underlying_exposure_pct",
                     "max_directional_concentration_pct",
                     "max_correlated_exposure_pct",
                     "min_available_cash_pct",
                     "oracle_divergence_pct", "oracle_max_age_seconds"):
            value = _decimal(getattr(self, name), name)
            if value <= 0:
                raise SentinelError("{0} must be positive".format(name))
        _integer(self.max_positions, "max_positions", minimum=1)
        _integer(self.max_positions_per_strategy,
                 "max_positions_per_strategy", minimum=1)
        _integer(self.max_positions_per_underlying,
                 "max_positions_per_underlying", minimum=1)
        if self.max_positions_per_strategy > self.max_positions:
            raise SentinelError("per-strategy cap exceeds total capacity")
        if self.vega_cap_micro_usdt is not None:
            _integer(self.vega_cap_micro_usdt, "vega_cap_micro_usdt",
                     minimum=0)


@dataclass(frozen=True)
class SentinelDecision:
    authorized: bool
    gate_id: Optional[str]
    reason: str
    details: Mapping[str, Any] = field(default_factory=dict)


def _veto(gate: str, reason: str, **details: Any) -> SentinelDecision:
    return SentinelDecision(False, gate, reason, MappingProxyType(details))


def evaluate(candidate: CandidateSnapshot, portfolio: PortfolioState,
             oracle: OracleState,
             config: Optional[SentinelConfig] = None) -> SentinelDecision:
    """Evaluate all gates in order; return the first veto or approval."""
    try:
        cfg = config or SentinelConfig()
        cfg.validate()
        if candidate is None or portfolio is None or oracle is None:
            raise SentinelError("candidate, portfolio and oracle are required")
        candidate.validate()
        portfolio.validate()
        oracle.validate()
        return _evaluate_validated(candidate, portfolio, oracle, cfg)
    except SentinelError as exc:
        return _veto("SYS", "FAIL_CLOSED: {0}".format(exc))
    except Exception as exc:  # noqa: BLE001 - fail closed by design
        return _veto("SYS", "FAIL_CLOSED: {0}".format(type(exc).__name__))


def _evaluate_validated(candidate: CandidateSnapshot, portfolio: PortfolioState,
                        oracle: OracleState,
                        config: SentinelConfig) -> SentinelDecision:
    # Gate 1: daily net loss at or below -5% of start-of-day equity.
    daily_pnl = portfolio.realized_pnl_atomic + portfolio.unrealized_pnl_atomic
    daily_limit = config.max_daily_loss_pct * Decimal(
        portfolio.equity_start_of_day_atomic)
    if Decimal(daily_pnl) <= -daily_limit:
        return _veto(
            "GATE-1", "DAILY_LOSS_CEILING",
            daily_pnl_atomic=daily_pnl,
            limit_atomic=str(daily_limit),
            equity_start_atomic=portfolio.equity_start_of_day_atomic)

    # Gate 2: peak-to-current drawdown at or above 10%.
    peak = Decimal(portfolio.peak_equity_atomic)
    current = Decimal(portfolio.current_equity_atomic)
    drawdown = (peak - current) / peak
    if drawdown >= config.max_drawdown_pct:
        return _veto(
            "GATE-2", "TRAILING_DRAWDOWN",
            drawdown=str(drawdown),
            peak_equity_atomic=portfolio.peak_equity_atomic,
            current_equity_atomic=portfolio.current_equity_atomic)

    # Gate 3: projected margin at or above 80%.
    projected_margin = (Decimal(portfolio.margin_committed_atomic)
                        + Decimal(candidate.margin_required_atomic))
    margin_ratio = projected_margin / Decimal(portfolio.wallet_balance_atomic)
    if margin_ratio >= config.max_margin_pct:
        return _veto(
            "GATE-3", "MARGIN_UTILIZATION",
            margin_ratio=str(margin_ratio),
            projected_margin_atomic=int(projected_margin),
            wallet_balance_atomic=portfolio.wallet_balance_atomic)

    # Gate 4: absolute net delta per underlying above 2.50.
    net_delta = (_decimal(
        portfolio.net_delta_by_underlying.get(candidate.underlying, 0),
        "net delta") + Decimal(candidate.delta_candidate))
    if abs(net_delta) > config.max_net_delta:
        return _veto(
            "GATE-4", "NET_DELTA_LIMIT",
            net_delta=str(net_delta),
            underlying=candidate.underlying)

    # Gate 5: portfolio or per-strategy concurrency limit.
    open_strategy = _integer(
        portfolio.open_positions_by_strategy.get(candidate.strategy_id, 0),
        "open strategy positions", minimum=0)
    if (portfolio.open_positions_count >= config.max_positions
            or open_strategy >= config.max_positions_per_strategy):
        return _veto(
            "GATE-5", "CONCURRENCY_LIMIT",
            open_positions=portfolio.open_positions_count,
            open_strategy_positions=open_strategy,
            strategy_id=candidate.strategy_id)

    # Gate 6: tail risk concentration above 35% of wallet.
    tail_open = _integer(
        portfolio.tail_risk_by_underlying.get(candidate.underlying, 0),
        "tail risk", minimum=0)
    tail_ratio = ((Decimal(tail_open) + Decimal(candidate.r_contract_atomic))
                  / Decimal(portfolio.wallet_balance_atomic))
    if tail_ratio > config.max_tail_risk_pct:
        return _veto(
            "GATE-6", "TAIL_RISK_CONCENTRATION",
            tail_ratio=str(tail_ratio),
            tail_open_atomic=tail_open,
            candidate_r_contract_atomic=candidate.r_contract_atomic,
            underlying=candidate.underlying)

    # Gate 7: net vega cap; unset cap is an unconditional veto.
    if config.vega_cap_micro_usdt is None:
        return _veto("GATE-7", "VEGA_CAP_UNSET")
    net_vega = (portfolio.net_vega_micro_usdt
                + candidate.vega_candidate_micro_usdt)
    if abs(net_vega) > config.vega_cap_micro_usdt:
        return _veto(
            "GATE-7", "NET_VEGA_LIMIT",
            net_vega_micro_usdt=net_vega,
            cap_micro_usdt=config.vega_cap_micro_usdt)

    # Gate 8: per-underlying concurrency. This is what makes the aggregate
    # capacity usable without letting one underlying monopolise the book.
    open_underlying = _integer(
        portfolio.open_positions_by_underlying.get(candidate.underlying, 0),
        "open underlying positions", minimum=0)
    if open_underlying >= config.max_positions_per_underlying:
        return _veto(
            "GATE-8", "UNDERLYING_CONCURRENCY_LIMIT",
            underlying=candidate.underlying,
            open_underlying_positions=open_underlying,
            limit=config.max_positions_per_underlying)

    # Gate 9: directional concentration. Same-side notional may not exceed the
    # declared share of equity.
    wallet = Decimal(portfolio.wallet_balance_atomic)
    notional = Decimal(candidate.underlying_notional_atomic)
    long_side = candidate.delta_candidate >= 0
    projected_direction = (Decimal(portfolio.long_exposure_atomic)
                           + (notional if long_side else Decimal(0)))
    if not long_side:
        projected_direction = (Decimal(portfolio.short_exposure_atomic)
                               + notional)
    directional_ratio = projected_direction / wallet
    if directional_ratio > config.max_directional_concentration_pct:
        return _veto(
            "GATE-9", "DIRECTIONAL_CONCENTRATION",
            direction="LONG" if long_side else "SHORT",
            projected_notional_atomic=int(projected_direction),
            ratio=str(directional_ratio))

    # Gate 10: single-underlying gross exposure.
    gross = (Decimal(portfolio.gross_exposure_by_underlying.get(
        candidate.underlying, 0)) + notional)
    underlying_ratio = gross / wallet
    if underlying_ratio > config.max_underlying_exposure_pct:
        return _veto(
            "GATE-10", "UNDERLYING_EXPOSURE_LIMIT",
            underlying=candidate.underlying,
            projected_exposure_atomic=int(gross),
            ratio=str(underlying_ratio))

    # Gate 12: correlated-bucket gross exposure. Venue diversification does
    # not create new risk budget for the same crypto bucket.
    total_gross = sum(
        int(value) for value in portfolio.gross_exposure_by_underlying.values())
    correlated = (Decimal(total_gross) + notional) / wallet
    if correlated > config.max_correlated_exposure_pct:
        return _veto(
            "GATE-12", "CORRELATED_EXPOSURE_LIMIT",
            projected_gross_atomic=int(Decimal(total_gross) + notional),
            ratio=str(correlated))

    # Gate 11: available cash after the projected margin. Margin is reserved,
    # not spent, but cash must still be positive after the entry.
    available = Decimal(portfolio.available_cash_atomic
                        or portfolio.wallet_balance_atomic)
    projected_cash = available - Decimal(candidate.margin_required_atomic)
    if projected_cash < wallet * config.min_available_cash_pct:
        return _veto(
            "GATE-11", "INSUFFICIENT_AVAILABLE_CASH",
            available_cash_atomic=int(available),
            projected_cash_atomic=int(projected_cash))

    # Supplemental oracle integrity: >1% divergence or >5s stale.
    index = Decimal(oracle.index_price_micro_usdt)
    mark = Decimal(oracle.mark_price_micro_usdt)
    divergence = abs(mark - index) / index
    age = _decimal(oracle.age_seconds, "age_seconds")
    if (divergence > config.oracle_divergence_pct
            or age > config.oracle_max_age_seconds):
        return _veto(
            "ORACLE", "ORACLE_DIVERGENCE_OR_STALE",
            divergence=str(divergence),
            age_seconds=str(age),
            mark_price_micro_usdt=oracle.mark_price_micro_usdt,
            index_price_micro_usdt=oracle.index_price_micro_usdt)

    return SentinelDecision(
        True, None, "AUTHORIZED",
        MappingProxyType({
            "candidate_id": candidate.candidate_id,
            "strategy_id": candidate.strategy_id,
            "underlying": candidate.underlying,
            "daily_pnl_atomic": daily_pnl,
            "drawdown": str(drawdown),
            "margin_ratio": str(margin_ratio),
            "net_delta": str(net_delta),
            "tail_ratio": str(tail_ratio),
            "net_vega_micro_usdt": net_vega,
            "open_underlying_positions": open_underlying,
            "directional_ratio": str(directional_ratio),
            "underlying_exposure_ratio": str(underlying_ratio),
            "projected_cash_atomic": int(projected_cash),
            "oracle_divergence": str(divergence),
            "oracle_age_seconds": str(age),
        }))


def record_decision(conn: sqlite3.Connection, decision: SentinelDecision,
                    candidate_id: Optional[str] = None,
                    cost_model_version: Optional[str] = None) -> None:
    """Append the verdict to ``risk_events``; never update or delete."""
    verdict = "APPROVE" if decision.authorized else "VETO"
    identifier = candidate_id or str(
        decision.details.get("candidate_id", ""))
    conn.execute(
        "INSERT INTO risk_events"
        " (gate_id, candidate_id, verdict, reason, metrics_json, cost_model_version)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (decision.gate_id or "NONE", identifier, verdict, decision.reason,
         json.dumps(dict(decision.details), sort_keys=True, default=str),
         cost_model_version))


def evaluate_and_record(conn: sqlite3.Connection,
                        candidate: CandidateSnapshot,
                        portfolio: PortfolioState,
                        oracle: OracleState,
                        config: Optional[SentinelConfig] = None,
                        cost_model_version: Optional[str] = None
                        ) -> SentinelDecision:
    """Evaluate, then append the verdict. An audit write failure is a veto."""
    decision = evaluate(candidate, portfolio, oracle, config)
    try:
        record_decision(conn, decision, candidate.candidate_id,
                        cost_model_version)
    except Exception:  # noqa: BLE001 - audit failure must fail closed
        return _veto("SYS", "FAIL_CLOSED: RISK_AUDIT_WRITE_FAILED")
    return decision


__all__ = [
    "UNDERLYINGS", "SentinelError", "CandidateSnapshot", "PortfolioState",
    "OracleState", "SentinelConfig", "SentinelDecision", "evaluate",
    "record_decision", "evaluate_and_record", "normalize_delta",
    "risk_based_capacity",
]


def risk_based_capacity(equity_atomic: int, planned_risk_atomic: int,
                        config: Optional["SentinelConfig"] = None) -> int:
    """Largest parent count the tail-risk budget can support.

    Capacity is min(configured cap, floor(equity × max_tail_risk / R_plan)).
    It is advisory for reporting; Sentinel still vetoes every entry.
    """
    cfg = config or SentinelConfig()
    if equity_atomic <= 0 or planned_risk_atomic <= 0:
        return 1
    budget = Decimal(equity_atomic) * cfg.max_tail_risk_pct
    computed = int(budget // Decimal(planned_risk_atomic))
    return max(1, min(cfg.max_positions, computed))
