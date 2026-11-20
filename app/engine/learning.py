"""Strategy × instrument × direction × regime learning.

The scorecard owns the 20×6 experience buckets. This module owns the finer
combination ledger required by amendment 3.0.0:

* every closed parent writes one immutable ``combination_outcomes`` row;
* aggregate statistics are updated in the same transaction;
* promotion is a *diagnostic flag*, never an automatic sizing or eligibility
  change, and requires sample size, multiple trading days, positive after-cost
  expectancy, out-of-sample evidence and a multiple-comparison correction.

Nothing here can override the Sentinel or a risk gate.
"""
from __future__ import annotations

import datetime as dt
import sqlite3
import statistics
from decimal import Decimal
from typing import Any, Dict, List, Mapping, Optional

UTC = dt.timezone.utc
MIN_OBSERVATIONS = 30
MIN_TRADING_DAYS = 5
MIN_OOS_OBSERVATIONS = 10
FAMILY_ALPHA_Z = 1.96


class LearningError(ValueError):
    """Invalid learning input."""


def _now() -> str:
    return dt.datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _day(stamp: str) -> str:
    return str(stamp)[:10]


def record_outcome(conn: sqlite3.Connection, trade_id: str,
                   strategy_id: str, instrument_symbol: str, exchange: str,
                   direction: str, regime_id: str, outcome: str,
                   gross_pnl_micro_usdt: int, net_pnl_micro_usdt: int,
                   fees_micro_usdt: int, funding_micro_usdt: int,
                   closed_at: str, timeframe: str = "5m") -> None:
    """Write one immutable outcome and update its aggregate inside the caller's
    settlement transaction. Duplicate trade ids are ignored, not re-counted."""
    if not trade_id or not strategy_id or not instrument_symbol:
        raise LearningError("trade, strategy and instrument are required")
    if outcome not in ("WIN", "LOSS", "SCRATCH"):
        raise LearningError("invalid outcome")
    cursor = conn.execute(
        "INSERT OR IGNORE INTO combination_outcomes (trade_id, strategy_id,"
        " instrument_symbol, exchange, direction, regime_id, timeframe,"
        " gross_pnl_micro_usdt, net_pnl_micro_usdt, fees_micro_usdt,"
        " funding_micro_usdt, outcome, closed_at, created_at)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (trade_id, strategy_id, instrument_symbol, exchange, direction,
         regime_id, timeframe, int(gross_pnl_micro_usdt),
         int(net_pnl_micro_usdt), int(fees_micro_usdt),
         int(funding_micro_usdt), outcome, closed_at, _now()))
    if cursor.rowcount <= 0:
        return
    key = (strategy_id, instrument_symbol, direction, regime_id, timeframe,
           exchange)
    row = conn.execute(
        "SELECT observations, wins, losses, scratches, gross_pnl_micro_usdt,"
        " net_pnl_micro_usdt, fees_micro_usdt, funding_micro_usdt,"
        " distinct_days FROM strategy_instrument_stats"
        " WHERE strategy_id=? AND instrument_symbol=? AND direction=?"
        " AND regime_id=? AND timeframe=? AND exchange=?", key).fetchone()
    observations = 0 if row is None else int(row[0])
    wins = 0 if row is None else int(row[1])
    losses = 0 if row is None else int(row[2])
    scratches = 0 if row is None else int(row[3])
    gross_sum = 0 if row is None else int(row[4])
    net_sum = 0 if row is None else int(row[5])
    fee_sum = 0 if row is None else int(row[6])
    funding_sum = 0 if row is None else int(row[7])
    observations += 1
    wins += 1 if outcome == "WIN" else 0
    losses += 1 if outcome == "LOSS" else 0
    scratches += 1 if outcome == "SCRATCH" else 0
    gross_sum += int(gross_pnl_micro_usdt)
    net_sum += int(net_pnl_micro_usdt)
    fee_sum += int(fees_micro_usdt)
    funding_sum += int(funding_micro_usdt)
    days = conn.execute(
        "SELECT COUNT(DISTINCT substr(closed_at,1,10))"
        " FROM combination_outcomes WHERE strategy_id=? AND"
        " instrument_symbol=? AND direction=? AND regime_id=?"
        " AND timeframe=? AND exchange=?", key).fetchone()[0]
    total = conn.execute(
        "SELECT COUNT(*) FROM combination_outcomes WHERE strategy_id=? AND"
        " instrument_symbol=? AND direction=? AND regime_id=?"
        " AND timeframe=? AND exchange=?", key).fetchone()[0]
    oos_n = max(1, int(total) // 3)
    oos_net = int(conn.execute(
        "SELECT COALESCE(SUM(net_pnl_micro_usdt),0) FROM ("
        " SELECT net_pnl_micro_usdt FROM combination_outcomes"
        " WHERE strategy_id=? AND instrument_symbol=? AND direction=?"
        " AND regime_id=? AND timeframe=? AND exchange=?"
        " ORDER BY id DESC LIMIT ?)", key + (oos_n,)).fetchone()[0])
    conn.execute(
        "INSERT INTO strategy_instrument_stats"
        " (strategy_id, instrument_symbol, exchange, direction, regime_id,"
        " timeframe, observations, wins, losses, scratches,"
        " gross_pnl_micro_usdt, net_pnl_micro_usdt, fees_micro_usdt,"
        " funding_micro_usdt, distinct_days, oos_observations,"
        " oos_net_micro_usdt, lifecycle_state, updated_at)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'PAPER_EXPLORATION',?)"
        " ON CONFLICT(strategy_id, instrument_symbol, direction, regime_id,"
        " timeframe, exchange) DO UPDATE SET"
        " observations=excluded.observations, wins=excluded.wins,"
        " losses=excluded.losses, scratches=excluded.scratches,"
        " gross_pnl_micro_usdt=excluded.gross_pnl_micro_usdt,"
        " net_pnl_micro_usdt=excluded.net_pnl_micro_usdt,"
        " fees_micro_usdt=excluded.fees_micro_usdt,"
        " funding_micro_usdt=excluded.funding_micro_usdt,"
        " distinct_days=excluded.distinct_days,"
        " oos_observations=excluded.oos_observations,"
        " oos_net_micro_usdt=excluded.oos_net_micro_usdt,"
        " updated_at=excluded.updated_at",
        (strategy_id, instrument_symbol, exchange, direction, regime_id,
         timeframe, observations, wins, losses, scratches, gross_sum,
         net_sum, fee_sum, funding_sum, int(days), oos_n, oos_net, _now()))


def expectancy(observations: int, wins: int, losses: int,
               net_pnl_micro_usdt: int,
               gross_win_micro_usdt: int = 0,
               gross_loss_micro_usdt: int = 0) -> Dict[str, Any]:
    if observations <= 0:
        return {"n": 0, "win_rate": None, "expectancy_micro_usdt": None,
                "profit_factor": None, "break_even_win_rate": None,
                "gross_win_micro_usdt": 0, "gross_loss_micro_usdt": 0,
                "avg_win_micro_usdt": None, "avg_loss_micro_usdt": None,
                "net_pnl_micro_usdt": 0}
    win_rate = Decimal(wins) / Decimal(observations)
    gross_win = Decimal(gross_win_micro_usdt)
    gross_loss = Decimal(gross_loss_micro_usdt)
    if gross_win == 0 and wins:
        gross_win = Decimal(max(0, net_pnl_micro_usdt))
    if gross_loss == 0 and losses:
        gross_loss = Decimal(max(0, -net_pnl_micro_usdt))
    avg_win = gross_win / Decimal(wins) if wins else Decimal(0)
    avg_loss = gross_loss / Decimal(losses) if losses else Decimal(0)
    profit_factor = (gross_win / gross_loss) if gross_loss > 0 else None
    break_even = (avg_loss / (avg_win + avg_loss)
                  if (avg_win + avg_loss) > 0 else None)
    return {
        "n": observations,
        "win_rate": str(win_rate),
        "expectancy_micro_usdt": str(
            Decimal(net_pnl_micro_usdt) / Decimal(observations)),
        "profit_factor": None if profit_factor is None else str(profit_factor),
        "break_even_win_rate": None if break_even is None else str(break_even),
        "gross_win_micro_usdt": int(gross_win),
        "gross_loss_micro_usdt": int(gross_loss),
        "avg_win_micro_usdt": (
            None if not wins else str(avg_win)),
        "avg_loss_micro_usdt": (
            None if not losses else str(avg_loss)),
        "net_pnl_micro_usdt": int(net_pnl_micro_usdt),
    }


def _z_score(conn: sqlite3.Connection, key: tuple) -> Optional[Decimal]:
    rows = [int(row[0]) for row in conn.execute(
        "SELECT net_pnl_micro_usdt FROM combination_outcomes"
        " WHERE strategy_id=? AND instrument_symbol=? AND direction=?"
        " AND regime_id=? AND timeframe=? AND exchange=?", key)]
    if len(rows) < 2:
        return None
    mean = statistics.fmean(rows)
    stdev = statistics.pstdev(rows)
    if stdev == 0:
        return None
    return Decimal(str(mean / (stdev / (len(rows) ** 0.5))))


def promotion_eligible(conn: sqlite3.Connection, strategy_id: str,
                       instrument_symbol: str, direction: str,
                       regime_id: str, timeframe: str, exchange: str,
                       comparisons: int = 1) -> Dict[str, Any]:
    """Evaluate the amendment 3.0 promotion gate. No side effects."""
    key = (strategy_id, instrument_symbol, direction, regime_id, timeframe,
           exchange)
    row = conn.execute(
        "SELECT observations, wins, losses, scratches, net_pnl_micro_usdt,"
        " distinct_days, oos_observations, oos_net_micro_usdt"
        " FROM strategy_instrument_stats WHERE strategy_id=? AND"
        " instrument_symbol=? AND direction=? AND regime_id=?"
        " AND timeframe=? AND exchange=?", key).fetchone()
    if row is None:
        return {"eligible": False, "reason": "NO_OBSERVATIONS"}
    n, wins, losses, _scratches, net, days, oos_n, oos_net = (
        int(row[0]), int(row[1]), int(row[2]), int(row[3]), int(row[4]),
        int(row[5]), int(row[6]), int(row[7]))
    if n < MIN_OBSERVATIONS:
        return {"eligible": False, "reason": "INSUFFICIENT_SAMPLE",
                "observations": n}
    if days < MIN_TRADING_DAYS:
        return {"eligible": False, "reason": "INSUFFICIENT_DAYS",
                "distinct_days": days}
    if net <= 0:
        return {"eligible": False, "reason": "NEGATIVE_AFTER_COST_EXPECTANCY"}
    if oos_n < MIN_OOS_OBSERVATIONS:
        return {"eligible": False, "reason": "INSUFFICIENT_OOS"}
    if oos_net <= 0:
        return {"eligible": False, "reason": "NEGATIVE_OOS_EXPECTANCY"}
    z = _z_score(conn, key)
    required = Decimal(str(FAMILY_ALPHA_Z)) * Decimal(
        max(1, int(comparisons))).sqrt()
    if z is None or z < required:
        return {"eligible": False, "reason": "MULTIPLE_COMPARISON_UNCERTAIN",
                "z": None if z is None else str(z),
                "required_z": str(required)}
    return {"eligible": True, "reason": "EVIDENCE_PASSED",
            "observations": n, "distinct_days": days,
            "expectancy": expectancy(n, wins, losses, net)}


def out_of_sample_validation(conn: sqlite3.Connection, strategy_id: str,
                         instrument_symbol: str, direction: str,
                         regime_id: str, timeframe: str, exchange: str,
                         in_sample_fraction: float = 0.7) -> Dict[str, Any]:
    """Chronological in-sample / out-of-sample partition of realised outcomes.

    This is validation of recorded paper outcomes, not historical parameter
    fitting. It never feeds execution.
    """
    key = (strategy_id, instrument_symbol, direction, regime_id, timeframe,
           exchange)
    rows = [int(row[0]) for row in conn.execute(
        "SELECT net_pnl_micro_usdt FROM combination_outcomes"
        " WHERE strategy_id=? AND instrument_symbol=? AND direction=?"
        " AND regime_id=? AND timeframe=? AND exchange=? ORDER BY id", key)]
    if len(rows) < 2:
        return {"status": "INSUFFICIENT_SAMPLE", "n": len(rows)}
    split = max(1, min(len(rows) - 1, int(len(rows) * in_sample_fraction)))
    inside = rows[:split]
    outside = rows[split:]
    return {
        "status": "OK",
        "n": len(rows),
        "in_sample": {"n": len(inside), "net": sum(inside)},
        "out_of_sample": {"n": len(outside), "net": sum(outside)},
        "oos_positive": sum(outside) > 0,
    }


def metrics_for(conn: sqlite3.Connection, key: tuple) -> Dict[str, int]:
    row = conn.execute(
        "SELECT COUNT(*),"
        " COALESCE(SUM(CASE WHEN net_pnl_micro_usdt > 0"
        "  THEN net_pnl_micro_usdt ELSE 0 END),0),"
        " COALESCE(SUM(CASE WHEN net_pnl_micro_usdt < 0"
        "  THEN -net_pnl_micro_usdt ELSE 0 END),0),"
        " COALESCE(SUM(net_pnl_micro_usdt),0)"
        " FROM combination_outcomes WHERE strategy_id=? AND"
        " instrument_symbol=? AND direction=? AND regime_id=?"
        " AND timeframe=? AND exchange=?", key).fetchone()
    return {"n": int(row[0]), "gross_win": int(row[1]),
            "gross_loss": int(row[2]), "net": int(row[3])}


def snapshot(conn: sqlite3.Connection, limit: int = 200) -> Dict[str, Any]:
    rows = conn.execute(
        "SELECT strategy_id, instrument_symbol, exchange, direction,"
        " regime_id, timeframe, observations, wins, losses, scratches,"
        " net_pnl_micro_usdt, gross_pnl_micro_usdt, fees_micro_usdt,"
        " funding_micro_usdt, distinct_days, lifecycle_state"
        " FROM strategy_instrument_stats"
        " ORDER BY net_pnl_micro_usdt DESC LIMIT ?", (int(limit),)).fetchall()
    items = []
    for row in rows:
        key = (row[0], row[1], row[3], row[4], row[5], row[2])
        metrics = metrics_for(conn, key)
        promotion = promotion_eligible(conn, *key)
        items.append({
            "strategy_id": row[0], "instrument_symbol": row[1],
            "exchange": row[2], "direction": row[3], "regime_id": row[4],
            "timeframe": row[5], "observations": row[6], "wins": row[7],
            "losses": row[8], "scratches": row[9],
            "net_pnl_micro_usdt": row[10], "gross_pnl_micro_usdt": row[11],
            "fees_micro_usdt": row[12], "funding_micro_usdt": row[13],
            "distinct_days": row[14], "lifecycle_state": row[15],
            "gross_win_micro_usdt": metrics["gross_win"],
            "gross_loss_micro_usdt": metrics["gross_loss"],
            "expectancy": expectancy(
                int(row[6]), int(row[7]), int(row[8]), int(row[10]),
                metrics["gross_win"], metrics["gross_loss"]),
            "promotion": promotion,
        })
    return {"combinations": items}


__all__ = [
    "UTC", "MIN_OBSERVATIONS", "MIN_TRADING_DAYS", "MIN_OOS_OBSERVATIONS",
    "FAMILY_ALPHA_Z", "LearningError", "record_outcome", "expectancy",
    "promotion_eligible", "out_of_sample_validation", "metrics_for",
    "snapshot",
]
