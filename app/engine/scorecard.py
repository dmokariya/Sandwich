"""Constitutional experience scorecard.

Atomic implementation of Article VI over ``strategy_regime_matrix`` and
``score_events``:

* R-multiple economic outcome classification (WIN/SCRATCH/LOSS);
* 10-step integer win/loss counters and +10/-5 score events;
* one transaction per closed parent trade;
* observational Welford mean/variance and one-sided 95% LCB.

The R-multiple is the authoritative classifier under the owner amendment of
2026-11-19. It is computed with exact Decimal arithmetic from integer atomic
P&L and the planned risk denominator.
"""
from __future__ import annotations

import datetime as dt
import sqlite3
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from enum import Enum
from typing import List, Optional, Sequence, Tuple

R_WIN = Decimal("0.35")
R_LOSS = Decimal("-0.10")
T95 = {
    2: "6.314", 3: "2.920", 4: "2.353", 5: "2.132", 6: "2.015",
    7: "1.943", 8: "1.895", 9: "1.860", 10: "1.833", 11: "1.812",
    12: "1.796", 13: "1.782", 14: "1.771", 15: "1.761", 16: "1.753",
    17: "1.746", 18: "1.740", 19: "1.734", 20: "1.729", 21: "1.725",
    22: "1.721", 23: "1.717", 24: "1.714", 25: "1.711", 26: "1.708",
    27: "1.706", 28: "1.703", 29: "1.701", 30: "1.699",
}


class ScorecardError(ValueError):
    """Invalid trade classification or impossible scorecard transition."""


class Outcome(str, Enum):
    WIN = "WIN"
    LOSS = "LOSS"
    SCRATCH = "SCRATCH"


def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _integer(value: object, field: str) -> int:
    if isinstance(value, bool) or isinstance(value, float):
        raise ScorecardError("{0} must be an integer".format(field))
    try:
        result = int(value)
    except (TypeError, ValueError) as exc:
        raise ScorecardError("{0} must be an integer".format(field)) from exc
    if result != value:
        raise ScorecardError("{0} must be an integer".format(field))
    return result


def classify_outcome(net_pnl_micro_usdt: int, r_plan_atomic: int
                     ) -> Tuple[Outcome, Decimal]:
    """Classify a closed trade from its post-cost R-multiple.

    ``WIN`` at ``R >= +0.35``, ``SCRATCH`` in ``[-0.10, +0.35)`` and ``LOSS``
    below ``-0.10``. The comparison is exact Decimal arithmetic. A missing or
    non-positive risk denominator fails closed.
    """
    net = _integer(net_pnl_micro_usdt, "net_pnl_micro_usdt")
    risk = _integer(r_plan_atomic, "r_plan_atomic")
    if risk <= 0:
        raise ScorecardError("r_plan_atomic must be positive")
    try:
        value = Decimal(net) / Decimal(risk)
    except (InvalidOperation, ZeroDivisionError) as exc:
        raise ScorecardError("invalid R multiple") from exc
    if not value.is_finite():
        raise ScorecardError("R multiple must be finite")
    if value >= R_WIN:
        return Outcome.WIN, value
    if value >= R_LOSS:
        return Outcome.SCRATCH, value
    return Outcome.LOSS, value


def r_multiple(net_pnl_micro_usdt: int, r_plan_atomic: int) -> Decimal:
    """Return the exact R-multiple used by classification."""
    return classify_outcome(net_pnl_micro_usdt, r_plan_atomic)[1]


def _r_x10000(value: Decimal) -> int:
    return int((value * Decimal(10000)).quantize(
        Decimal("1"), rounding=ROUND_HALF_UP))


@dataclass(frozen=True)
class Diagnostics:
    n: int
    mean: Optional[Decimal]
    variance: Optional[Decimal]
    stddev: Optional[Decimal]
    t_value: Optional[Decimal]
    lcb_95: Optional[Decimal]


@dataclass(frozen=True)
class ScorecardResult:
    trade_id: str
    outcome: Outcome
    r_multiple: Decimal
    score_delta: int
    wins_counter: int
    losses_counter: int
    experience_score: int
    total_promotions: int
    total_demotions: int
    diagnostics: Diagnostics


def _t_value(n: int) -> Optional[Decimal]:
    if n < 2:
        return None
    if n > 30:
        return Decimal("1.645")
    return Decimal(T95[n])


def welford_diagnostics(samples: Sequence[Decimal]) -> Diagnostics:
    """Observational Welford recurrence; no state is written."""
    n = 0
    mean = Decimal(0)
    s = Decimal(0)
    for value in samples:
        if not isinstance(value, Decimal) or not value.is_finite():
            raise ScorecardError("diagnostic sample must be a finite Decimal")
        n += 1
        delta = value - mean
        mean += delta / n
        s += delta * (value - mean)
    if n < 2:
        return Diagnostics(n, mean if n else None, None, None, None, None)
    variance = s / (n - 1)
    stddev = variance.sqrt()
    t_value = _t_value(n)
    lcb = mean - t_value * stddev / Decimal(n).sqrt()
    return Diagnostics(n, mean, variance, stddev, t_value, lcb)


def _samples(conn: sqlite3.Connection, strategy_id: str,
             regime_id: str) -> List[Decimal]:
    rows = conn.execute(
        "SELECT r_multiple_x10000 FROM score_events"
        " WHERE strategy_id = ? AND regime_id = ? ORDER BY id",
        (strategy_id, regime_id)).fetchall()
    return [Decimal(row[0]) / Decimal(10000) for row in rows
            if row[0] is not None]


def diagnostics_for(conn: sqlite3.Connection, strategy_id: str,
                    regime_id: str) -> Diagnostics:
    return welford_diagnostics(_samples(conn, strategy_id, regime_id))


def _bucket(conn: sqlite3.Connection, strategy_id: str, regime_id: str):
    row = conn.execute(
        "SELECT experience_score, wins_counter, losses_counter,"
        " total_promotions, total_demotions"
        " FROM strategy_regime_matrix WHERE strategy_id = ? AND regime_id = ?",
        (strategy_id, regime_id)).fetchone()
    if row is None:
        raise ScorecardError("unregistered strategy/regime bucket")
    score = _integer(row[0], "experience_score")
    wins = _integer(row[1], "wins_counter")
    losses = _integer(row[2], "losses_counter")
    promotions = _integer(row[3], "total_promotions")
    demotions = _integer(row[4], "total_demotions")
    if not (0 <= wins <= 9 and 0 <= losses <= 9):
        raise ScorecardError("bucket counters are out of range")
    return score, wins, losses, promotions, demotions


def apply_trade_locked(conn: sqlite3.Connection, trade_id: str,
                       strategy_id: str, regime_id: str,
                       net_pnl_micro_usdt: int,
                       r_plan_atomic: int) -> ScorecardResult:
    """Apply one closed trade inside the caller's transaction.

    The settlement path calls this after every leg is closed so the parent
    close, the bucket update and the ``score_events`` row commit together.
    """
    if not isinstance(trade_id, str) or not trade_id.strip():
        raise ScorecardError("trade_id is required")
    if not isinstance(strategy_id, str) or not strategy_id:
        raise ScorecardError("strategy_id is required")
    if not isinstance(regime_id, str) or not regime_id:
        raise ScorecardError("regime_id is required")
    if not conn.in_transaction:
        raise ScorecardError("apply_trade_locked requires an open transaction")

    net = _integer(net_pnl_micro_usdt, "net_pnl_micro_usdt")
    outcome, diagnostic = classify_outcome(net, r_plan_atomic)

    score, wins, losses, promotions, demotions = _bucket(
        conn, strategy_id, regime_id)
    score_delta = 0
    new_wins, new_losses = wins, losses
    if outcome is Outcome.WIN:
        new_wins = (wins + 1) % 10
        if wins == 9:
            score_delta = 10
            promotions += 1
            score += 10
    elif outcome is Outcome.LOSS:
        new_losses = (losses + 1) % 10
        if losses == 9:
            score_delta = -5
            demotions += 1
            score -= 5

    conn.execute(
        "UPDATE strategy_regime_matrix SET experience_score = ?,"
        " wins_counter = ?, losses_counter = ?, total_promotions = ?,"
        " total_demotions = ?, updated_at = ?"
        " WHERE strategy_id = ? AND regime_id = ?",
        (score, new_wins, new_losses, promotions, demotions, now_iso(),
         strategy_id, regime_id))
    conn.execute(
        "INSERT INTO score_events"
        " (trade_id, strategy_id, regime_id, outcome, score_delta,"
        " net_pnl_micro_usdt, r_multiple_x10000)"
        " VALUES (?,?,?,?,?,?,?)",
        (trade_id, strategy_id, regime_id, outcome.value, score_delta, net,
         _r_x10000(diagnostic)))

    return ScorecardResult(
        trade_id=trade_id,
        outcome=outcome,
        r_multiple=diagnostic,
        score_delta=score_delta,
        wins_counter=new_wins,
        losses_counter=new_losses,
        experience_score=score,
        total_promotions=promotions,
        total_demotions=demotions,
        diagnostics=diagnostics_for(conn, strategy_id, regime_id),
    )


def record_trade(conn: sqlite3.Connection, trade_id: str, strategy_id: str,
                 regime_id: str, net_pnl_micro_usdt: int,
                 r_plan_atomic: int) -> ScorecardResult:
    """Atomically classify one closed parent trade and update its bucket."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        if conn.execute(
                "SELECT 1 FROM score_events WHERE trade_id = ? LIMIT 1",
                (trade_id,)).fetchone() is not None:
            raise ScorecardError("duplicate trade_id")
        result = apply_trade_locked(
            conn, trade_id, strategy_id, regime_id, net_pnl_micro_usdt,
            r_plan_atomic)
        conn.execute("COMMIT")
    except sqlite3.IntegrityError as exc:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise ScorecardError(
            "duplicate trade_id or invalid score event") from exc
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    return result


__all__ = [
    "ScorecardError", "Outcome", "Diagnostics", "ScorecardResult",
    "classify_outcome", "r_multiple", "welford_diagnostics",
    "diagnostics_for", "apply_trade_locked", "record_trade",
]
