"""Continuous-session horology and dynamic time-stops.

The strategy family and its ``max_hold_minutes`` are read from the frozen
``app.domain.strategies`` registry. There is no second mapping in this module.

Delta Exchange India settlement is treated as 08:00 UTC, with a mandatory
15-minute exit buffer (07:45 UTC). A calendar/diagonal caller must pass the
front-leg expiry; ``evaluate_calendar_position_horology`` validates the back-leg
sequence.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from typing import Optional

from app.domain import strategies

UTC = dt.timezone.utc
EXPIRY_BUFFER = dt.timedelta(minutes=15)
INVALID_TIME = "INVALID_TIME_SEQUENCE"


class HorologyError(ValueError):
    """Invalid strategy or timestamp input; the caller must fail closed."""


@dataclass(frozen=True)
class HorologyCheck:
    should_close: bool
    exit_reason: Optional[str]
    time_remaining_seconds: int
    minutes_to_settlement: int


def _utc(value: dt.datetime, field: str) -> dt.datetime:
    if not isinstance(value, dt.datetime):
        raise HorologyError("{0} must be a datetime".format(field))
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _invalid() -> HorologyCheck:
    return HorologyCheck(True, INVALID_TIME, 0, 0)


def evaluate_position_horology(
        strategy_id: str,
        opened_at_utc: dt.datetime,
        contract_expiry_utc: dt.datetime,
        current_time_utc: dt.datetime) -> HorologyCheck:
    """Evaluate one position's time stop and expiry proximity.

    ``contract_expiry_utc`` is the front-leg expiry for calendar/diagonal
    strategies. All arithmetic is naive-UTC or UTC-aware datetime arithmetic;
    no floating-point epoch seconds are used.
    """
    try:
        spec = strategies.get_strategy(strategy_id)
    except strategies.StrategyError as exc:
        raise HorologyError("unknown strategy {0!r}".format(strategy_id)) from exc

    opened = _utc(opened_at_utc, "opened_at_utc")
    expiry = _utc(contract_expiry_utc, "contract_expiry_utc")
    current = _utc(current_time_utc, "current_time_utc")

    if opened > current or current > expiry or opened > expiry:
        return _invalid()

    time_stop = opened + dt.timedelta(minutes=spec.max_hold_minutes)
    expiry_exit = expiry - EXPIRY_BUFFER
    if time_stop <= expiry_exit:
        exit_at = time_stop
        reason = "TIME_STOP_EXCEEDED"
    else:
        exit_at = expiry_exit
        reason = "EXPIRY_PROXIMITY_EXIT"

    remaining = max(0, int((exit_at - current).total_seconds()))
    minutes_to_settlement = max(
        0, int((expiry - current).total_seconds() // 60))
    should_close = current >= exit_at
    return HorologyCheck(
        should_close=should_close,
        exit_reason=reason if should_close else None,
        time_remaining_seconds=remaining,
        minutes_to_settlement=minutes_to_settlement,
    )


def evaluate_calendar_position_horology(
        strategy_id: str,
        opened_at_utc: dt.datetime,
        front_leg_expiry_utc: dt.datetime,
        back_leg_expiry_utc: dt.datetime,
        current_time_utc: dt.datetime) -> HorologyCheck:
    """Calendar/diagonal helper: front-leg expiry governs the hard exit."""
    try:
        spec = strategies.get_strategy(strategy_id)
    except strategies.StrategyError as exc:
        raise HorologyError("unknown strategy {0!r}".format(strategy_id)) from exc
    if spec.family != "CALENDAR":
        raise HorologyError("strategy is not a calendar family")
    front = _utc(front_leg_expiry_utc, "front_leg_expiry_utc")
    back = _utc(back_leg_expiry_utc, "back_leg_expiry_utc")
    if back <= front:
        return _invalid()
    return evaluate_position_horology(
        strategy_id, opened_at_utc, front, current_time_utc)


__all__ = [
    "UTC", "EXPIRY_BUFFER", "INVALID_TIME", "HorologyError", "HorologyCheck",
    "evaluate_position_horology", "evaluate_calendar_position_horology",
]
