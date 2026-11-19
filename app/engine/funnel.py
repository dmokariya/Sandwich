"""Persistent rejection-reason counters for every pipeline stage.

The dashboard must never hide a rejected candidate. This module records one
upsert per (IST day, stage, reason). It is observational: no counter can approve,
veto or size a trade. Counters survive restarts because they live in SQLite.

IST is a fixed +05:30 offset (Asia/Kolkata has no daylight saving in the
current era), so the day boundary is exact without a timezone database.
"""
from __future__ import annotations

import datetime as dt
import sqlite3
from typing import Dict, Iterable, List, Mapping, Optional

UTC = dt.timezone.utc
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
DAY_FORMAT = "%Y-%m-%d"

CANDLE = "candles_evaluated"
BULLISH = "bullish_opportunities"
BEARISH = "bearish_opportunities"
NEUTRAL = "neutral_assessments"
RANGE = "range_assessments"
HIGH_VOL = "high_volatility_assessments"
INSUFFICIENT = "insufficient_assessments"
SIGNAL = "strategy_signals"
CANDIDATE = "candidates_constructed"
REJECT_CONTRACT = "rejected_contract_selection"
REJECT_LIQUIDITY = "rejected_liquidity"
REJECT_SENTINEL = "rejected_sentinel"
REJECT_DUPLICATE = "rejected_duplicate_signal"
REJECT_STALE = "rejected_stale_snapshot"
ENTRY = "paper_entries"
CLOSED = "positions_closed"
WIN = "wins"
LOSS = "losses"
SCRATCH = "scratches"
PROMOTION = "promotions"
DEMOTION = "demotions"
EXIT_FAILED = "exit_failures"

STAGES = (
    CANDLE, BULLISH, BEARISH, NEUTRAL, RANGE, HIGH_VOL, INSUFFICIENT,
    SIGNAL, CANDIDATE, REJECT_CONTRACT, REJECT_LIQUIDITY, REJECT_SENTINEL,
    REJECT_DUPLICATE, REJECT_STALE, ENTRY, CLOSED, WIN, LOSS, SCRATCH,
    PROMOTION, DEMOTION, EXIT_FAILED,
)


def ist_day(moment: Optional[dt.datetime] = None) -> str:
    """Return the Asia/Kolkata calendar day as ``YYYY-MM-DD``."""
    if moment is None:
        moment = dt.datetime.now(UTC)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone(IST).strftime(DAY_FORMAT)


def day_bounds_utc(moment: Optional[dt.datetime] = None):
    """Return the inclusive/exclusive UTC bounds of the IST calendar day."""
    if moment is None:
        moment = dt.datetime.now(UTC)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    local = moment.astimezone(IST)
    start = local.replace(hour=0, minute=0, second=0, microsecond=0)
    end = start + dt.timedelta(days=1)
    return start.astimezone(UTC), end.astimezone(UTC)


def record(conn: sqlite3.Connection, stage: str, reason: str = "",
           amount: int = 1, moment: Optional[dt.datetime] = None) -> None:
    """Upsert one counter. A failure is ignored: telemetry never blocks trades."""
    if amount == 0:
        return
    day = ist_day(moment)
    try:
        conn.execute(
            "INSERT INTO pipeline_funnel (ist_date, stage, reason, count,"
            " updated_at) VALUES (?,?,?,?,?)"
            " ON CONFLICT(ist_date, stage, reason) DO UPDATE SET"
            " count = count + excluded.count, updated_at = excluded.updated_at",
            (day, stage, reason or "", int(amount),
             dt.datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"))
    except sqlite3.Error:
        return


def record_many(conn: sqlite3.Connection,
                items: Iterable[Mapping[str, object]],
                moment: Optional[dt.datetime] = None) -> None:
    for item in items:
        record(conn, str(item.get("stage") or ""),
               str(item.get("reason") or ""),
               int(item.get("count") or 1), moment)


def snapshot(conn: sqlite3.Connection,
             moment: Optional[dt.datetime] = None
             ) -> Dict[str, object]:
    """Return today's stage totals and the rejection breakdown."""
    day = ist_day(moment)
    rows = conn.execute(
        "SELECT stage, reason, count FROM pipeline_funnel"
        " WHERE ist_date = ? ORDER BY stage, reason", (day,)).fetchall()
    totals: Dict[str, int] = {}
    rejections: List[Dict[str, object]] = []
    for stage, reason, count in rows:
        totals[stage] = totals.get(stage, 0) + int(count)
        if stage.startswith("rejected_") and reason:
            rejections.append({
                "stage": stage, "reason": reason, "count": int(count)})
    populated = {stage: totals.get(stage, 0) for stage in STAGES}
    populated["ist_date"] = day
    populated["rejections"] = rejections
    return populated


def start_of_day_ist(moment: Optional[dt.datetime] = None) -> dt.datetime:
    return day_bounds_utc(moment)[0]


__all__ = [
    "UTC", "IST", "DAY_FORMAT", "CANDLE", "BULLISH", "BEARISH", "NEUTRAL",
    "RANGE", "HIGH_VOL", "INSUFFICIENT", "SIGNAL", "CANDIDATE",
    "REJECT_CONTRACT", "REJECT_LIQUIDITY", "REJECT_SENTINEL",
    "REJECT_DUPLICATE", "REJECT_STALE", "ENTRY", "CLOSED", "WIN", "LOSS",
    "SCRATCH", "PROMOTION", "DEMOTION", "EXIT_FAILED", "STAGES", "ist_day",
    "day_bounds_utc", "record", "record_many", "snapshot", "start_of_day_ist",
]
