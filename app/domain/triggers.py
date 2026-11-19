"""Declarative technical entry triggers for the frozen twenty strategies.

Ported from the declarative reference catalogue and adapted to continuous
24/7 crypto:

* no IST session window and no cash square-off;
* the synthetic day is 00:00 UTC and the epoch-open scalp uses 00:00–00:30 UTC;
* "0DTE" means the nearest expiry is within 24 hours;
* all comparisons are ``Decimal`` against integer micro-USDT prices.

A candidate is constructed only when **both** a trigger set matches the
synchronized five-minute ``MarketView`` and the frozen structural contract is
valid. Triggers never size, score, rank or veto a trade; Layer 4 remains the
only veto.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Callable, Dict, Optional, Tuple

from app.domain.signals import MarketView

Condition = Callable[[MarketView], bool]
Direction = Callable[[MarketView], Optional[str]]


@dataclass(frozen=True)
class TriggerSpec:
    names: Tuple[str, ...]
    conditions: Tuple[Condition, ...]
    direction_for: Optional[Direction] = None

    def triggered(self, view: MarketView) -> bool:
        try:
            return all(check(view) for check in self.conditions)
        except (ArithmeticError, TypeError, ValueError):
            return False


def near(value: Decimal, reference: Optional[Decimal],
         tolerance: Decimal) -> bool:
    if reference is None or reference == 0:
        return value == 0
    return abs(value - reference) / abs(reference) <= tolerance


def _price(view: MarketView) -> Decimal:
    return Decimal(view.close_micro_usdt)


def _bullish_direction(view: MarketView) -> Optional[str]:
    if view.supertrend_up is None:
        return None
    bullish = view.supertrend_up is not False and _price(view) >= view.ema9
    return "CALL" if bullish else "PUT"


def _breakout_direction(view: MarketView) -> str:
    call_side = (_price(view) >= view.bb_upper
                 or _price(view) >= view.ema20)
    return "CALL" if call_side else "PUT"


def _reversion_direction(view: MarketView) -> str:
    oversold = (view.rsi14 is not None and view.rsi14 < 25)
    return "CALL" if oversold else "PUT"


def _day_range_pct(view: MarketView) -> Decimal:
    if view.close_micro_usdt <= 0:
        return Decimal(1000)
    return ((Decimal(view.day_high_micro_usdt)
             - Decimal(view.day_low_micro_usdt))
            / Decimal(view.close_micro_usdt) * Decimal(100))


TRIGGERS: Dict[str, TriggerSpec] = {
    "STRAT-01": TriggerSpec(
        ("close>ema9>ema20", "supertrend_up", "rsi60-75", "vol>1.5x"),
        (lambda v: _price(v) > v.ema9 > v.ema20,
         lambda v: v.supertrend_up is True,
         lambda v: v.rsi14 is not None and Decimal(60) <= v.rsi14 <= Decimal(75),
         lambda v: v.volume > Decimal("1.5") * v.vol_sma20)),
    "STRAT-02": TriggerSpec(
        ("close<ema9<ema20", "supertrend_down", "rsi25-40", "vol>1.5x"),
        (lambda v: _price(v) < v.ema9 < v.ema20,
         lambda v: v.supertrend_up is False,
         lambda v: v.rsi14 is not None and Decimal(25) <= v.rsi14 <= Decimal(40),
         lambda v: v.volume > Decimal("1.5") * v.vol_sma20)),
    "STRAT-03": TriggerSpec(
        ("close>ema20>ema50", "adx>20", "macd_hist>0"),
        (lambda v: _price(v) > v.ema20 > v.ema50,
         lambda v: v.adx > Decimal(20),
         lambda v: v.macd_hist is not None and v.macd_hist > 0)),
    "STRAT-04": TriggerSpec(
        ("close<ema20<ema50", "adx>20", "macd_hist<0"),
        (lambda v: _price(v) < v.ema20 < v.ema50,
         lambda v: v.adx > Decimal(20),
         lambda v: v.macd_hist is not None and v.macd_hist < 0)),
    "STRAT-05": TriggerSpec(
        ("close<=lower_bb", "rsi holding 30-55"),
        (lambda v: _price(v) <= v.bb_lower * Decimal("1.001"),
         lambda v: (v.rsi14 is not None
                    and Decimal(30) <= v.rsi14 <= Decimal(55)
                    and (v.rsi_prev is None or v.rsi14 >= v.rsi_prev - Decimal(2))))),
    "STRAT-06": TriggerSpec(
        ("close>=upper_bb", "rsi holding 45-70"),
        (lambda v: _price(v) >= v.bb_upper * Decimal("0.999"),
         lambda v: (v.rsi14 is not None
                    and Decimal(45) <= v.rsi14 <= Decimal(70)
                    and (v.rsi_prev is None or v.rsi14 <= v.rsi_prev + Decimal(2))))),
    "STRAT-07": TriggerSpec(
        ("adx<18", "bbw_rank<20", "atr_pct<25", "day_range<1%"),
        (lambda v: v.adx < Decimal(18),
         lambda v: v.bbw_rank < Decimal(20),
         lambda v: v.atr_pct < Decimal(25),
         lambda v: _day_range_pct(v) < Decimal(1))),
    "STRAT-08": TriggerSpec(
        ("adx<15", "atr_pct<10"),
        (lambda v: v.adx < Decimal(15),
         lambda v: v.atr_pct < Decimal(10))),
    "STRAT-09": TriggerSpec(
        ("bbw_rank<10", "close outside bb", "vol>2x"),
        (lambda v: v.bbw_rank < Decimal(10),
         lambda v: _price(v) > v.bb_upper or _price(v) < v.bb_lower,
         lambda v: v.volume > Decimal(2) * v.vol_sma20)),
    "STRAT-10": TriggerSpec(
        ("rv_pct>85", "3-day break", "atr rising", "kc inside bb"),
        (lambda v: v.rv_pct is not None and v.rv_pct > Decimal(85),
         lambda v: (_price(v) > Decimal(v.three_day_high_micro_usdt)
                    or _price(v) < Decimal(v.three_day_low_micro_usdt)),
         lambda v: v.atr14 > v.atr_prev5,
         lambda v: v.kc_upper < v.bb_upper and v.kc_lower > v.bb_lower)),
    "STRAT-11": TriggerSpec(
        ("bbw_rank<20", "15<=adx<25", "ema20>ema50"),
        (lambda v: v.bbw_rank < Decimal(20),
         lambda v: Decimal(15) <= v.adx < Decimal(25),
         lambda v: v.ema20 > v.ema50)),
    "STRAT-12": TriggerSpec(
        ("close>=vwap", "near vwap 0.2%", "rsi>=45", "close>ema20"),
        (lambda v: v.vwap_micro_usdt is not None
         and _price(v) > Decimal(v.vwap_micro_usdt) * Decimal("0.998"),
         lambda v: v.vwap_micro_usdt is not None
         and near(_price(v), Decimal(v.vwap_micro_usdt), Decimal("0.002")),
         lambda v: v.rsi14 is not None and v.rsi14 >= Decimal(45),
         lambda v: _price(v) > v.ema20)),
    "STRAT-13": TriggerSpec(
        ("close<=vwap", "near vwap 0.2%", "rsi<=55", "close<ema20"),
        (lambda v: v.vwap_micro_usdt is not None
         and _price(v) < Decimal(v.vwap_micro_usdt) * Decimal("1.002"),
         lambda v: v.vwap_micro_usdt is not None
         and near(_price(v), Decimal(v.vwap_micro_usdt), Decimal("0.002")),
         lambda v: v.rsi14 is not None and v.rsi14 <= Decimal(55),
         lambda v: _price(v) < v.ema20)),
    "STRAT-14": TriggerSpec(
        ("adx<20", "atr flat"),
        (lambda v: v.adx < Decimal(20),
         lambda v: (abs(v.atr14 - v.atr_prev5)
                    / max(v.atr14, Decimal(1))) < Decimal("0.15"))),
    "STRAT-15": TriggerSpec(
        ("nearest expiry<=24h", "vol>2.5x", "swing range break"),
        (lambda v: v.nearest_expiry_hours is not None
         and v.nearest_expiry_hours <= 24,
         lambda v: v.volume > Decimal("2.5") * v.vol_sma20,
         lambda v: (_price(v) > Decimal(v.swing_high_micro_usdt)
                    or _price(v) < Decimal(v.swing_low_micro_usdt))),
        direction_for=_bullish_direction),
    "STRAT-16": TriggerSpec(
        ("bbw_rank<15", "bb inside kc", "close outside bb"),
        (lambda v: v.bbw_rank < Decimal(15),
         lambda v: v.bb_upper < v.kc_upper and v.bb_lower > v.kc_lower,
         lambda v: _price(v) > v.bb_upper or _price(v) < v.bb_lower),
        direction_for=_breakout_direction),
    "STRAT-17": TriggerSpec(
        ("rv_pct>80", "close<ema50", "vol>1.5x", "3-day low break"),
        (lambda v: v.rv_pct is not None and v.rv_pct > Decimal(80),
         lambda v: _price(v) < v.ema50,
         lambda v: v.volume > Decimal("1.5") * v.vol_sma20,
         lambda v: _price(v) < Decimal(v.three_day_low_micro_usdt))),
    "STRAT-18": TriggerSpec(
        ("close>ema50", "vol>2x", "3-day high break"),
        (lambda v: _price(v) > v.ema50,
         lambda v: v.volume > Decimal(2) * v.vol_sma20,
         lambda v: _price(v) > Decimal(v.three_day_high_micro_usdt))),
    "STRAT-19": TriggerSpec(
        ("band wick + rsi extreme",),
        (lambda v: ((Decimal(v.day_low_micro_usdt) < v.bb_lower
                     and v.rsi14 is not None and v.rsi14 < Decimal(25))
                    or (Decimal(v.day_high_micro_usdt) > v.bb_upper
                        and v.rsi14 is not None and v.rsi14 > Decimal(75))),),
        direction_for=_reversion_direction),
    "STRAT-20": TriggerSpec(
        ("00:00-00:30 UTC window", "vol>3x", "supertrend defined"),
        (lambda v: v.minutes_from_epoch_open <= 30,
         lambda v: v.volume > Decimal(3) * v.vol_sma20,
         lambda v: v.supertrend_up is not None),
        direction_for=_bullish_direction),
}


def trigger_for(strategy_id: str) -> Optional[TriggerSpec]:
    return TRIGGERS.get(strategy_id)


assert len(TRIGGERS) == 20, "all twenty strategies require a trigger set"

__all__ = ["TriggerSpec", "TRIGGERS", "trigger_for", "near"]
