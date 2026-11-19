"""Synchronized five-minute market view for technical entry triggers.

This is a crypto adaptation of a declarative reference catalogue. It is
deliberately pure and deterministic:

* one immutable snapshot per closed five-minute bar;
* all monetary values are integer micro-USDT or exact ``Decimal``;
* no float is used for a monetary or classification decision;
* no session clock is assumed: crypto trades 24/7, so the synthetic day is
  00:00 UTC and the VWAP anchor is 00:00 UTC.

The view is observational input for the trigger layer in
``app/domain/triggers.py``. It never sizes a trade, changes a score or bypasses
Layer 4.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Dict, List, Optional, Sequence

from app.domain import regimes

UTC = dt.timezone.utc
WARMUP_BARS = 160
RV_WINDOW = 20
PERCENT_WINDOW = 150


@dataclass(frozen=True)
class MarketView:
    close_micro_usdt: int
    ema9: Decimal
    ema20: Decimal
    ema50: Decimal
    sma20: Decimal
    slope: Decimal
    adx: Decimal
    plus_di: Decimal
    minus_di: Decimal
    atr14: Decimal
    atr_prev5: Decimal
    atr_pct: Decimal
    macd_hist: Optional[Decimal]
    rsi14: Optional[Decimal]
    vwap_micro_usdt: Optional[int]
    supertrend_up: Optional[bool]
    bb_upper: Decimal
    bb_lower: Decimal
    percent_b: Decimal
    bbw: Decimal
    bbw_rank: Decimal
    rv_pct: Optional[Decimal]
    kc_upper: Decimal
    kc_lower: Decimal
    volume: Decimal
    vol_sma20: Decimal
    regime_id: Optional[str]
    minutes_from_epoch_open: int
    bars: int
    day_high_micro_usdt: int
    day_low_micro_usdt: int
    three_day_high_micro_usdt: int
    three_day_low_micro_usdt: int
    swing_high_micro_usdt: int
    swing_low_micro_usdt: int
    nearest_expiry_hours: Optional[int] = None
    pivots: Optional[Dict[str, Decimal]] = None
    # Added by amendment 2.0.0. Defaults keep fixtures and callers that build
    # a view by hand valid; ``build_view`` always populates them.
    rsi_prev: Optional[Decimal] = None
    ema200: Optional[Decimal] = None
    close_prev_micro_usdt: int = 0
    candle_open_at: str = ""

    def pct_from_vwap(self) -> Optional[Decimal]:
        if not self.vwap_micro_usdt:
            return None
        return ((Decimal(self.close_micro_usdt) - Decimal(self.vwap_micro_usdt))
                / Decimal(self.vwap_micro_usdt) * Decimal(100))


def _last(values: Sequence[Optional[Decimal]]) -> Optional[Decimal]:
    return values[-1] if values else None


def _finite(*values: Optional[Decimal]) -> bool:
    return all(value is not None and value.is_finite() for value in values)


def ema(values: Sequence[Decimal], period: int) -> List[Optional[Decimal]]:
    out: List[Optional[Decimal]] = [None] * len(values)
    if len(values) < period:
        return out
    seed = sum(values[:period], Decimal(0)) / Decimal(period)
    out[period - 1] = seed
    alpha = Decimal(2) / Decimal(period + 1)
    previous = seed
    for index in range(period, len(values)):
        previous = values[index] * alpha + previous * (1 - alpha)
        out[index] = previous
    return out


def sma(values: Sequence[Decimal], period: int) -> List[Optional[Decimal]]:
    out: List[Optional[Decimal]] = [None] * len(values)
    if len(values) < period:
        return out
    running = sum(values[:period], Decimal(0))
    out[period - 1] = running / Decimal(period)
    for index in range(period, len(values)):
        running += values[index] - values[index - period]
        out[index] = running / Decimal(period)
    return out


def _true_ranges(highs: Sequence[Decimal], lows: Sequence[Decimal],
                 closes: Sequence[Decimal]) -> List[Optional[Decimal]]:
    out: List[Optional[Decimal]] = [None] * len(closes)
    for index in range(1, len(closes)):
        out[index] = max(
            highs[index] - lows[index],
            abs(highs[index] - closes[index - 1]),
            abs(lows[index] - closes[index - 1]))
    return out


def atr(highs: Sequence[Decimal], lows: Sequence[Decimal],
        closes: Sequence[Decimal], period: int = 14) -> List[Optional[Decimal]]:
    trs = _true_ranges(highs, lows, closes)
    out: List[Optional[Decimal]] = [None] * len(closes)
    if len(closes) <= period:
        return out
    first = sum((value for value in trs[1:period + 1] if value is not None),
                Decimal(0)) / Decimal(period)
    out[period] = first
    for index in range(period + 1, len(closes)):
        out[index] = (out[index - 1] * Decimal(period - 1) + trs[index]) / Decimal(period)
    return out


def rsi(closes: Sequence[Decimal], period: int = 14) -> List[Optional[Decimal]]:
    out: List[Optional[Decimal]] = [None] * len(closes)
    if len(closes) <= period:
        return out
    gains = Decimal(0)
    losses = Decimal(0)
    for index in range(1, period + 1):
        change = closes[index] - closes[index - 1]
        if change > 0:
            gains += change
        else:
            losses -= change
    avg_gain = gains / Decimal(period)
    avg_loss = losses / Decimal(period)

    def _value(gain: Decimal, loss: Decimal) -> Decimal:
        if loss == 0:
            return Decimal(100) if gain > 0 else Decimal(50)
        rs = gain / loss
        return Decimal(100) - Decimal(100) / (Decimal(1) + rs)

    out[period] = _value(avg_gain, avg_loss)
    for index in range(period + 1, len(closes)):
        change = closes[index] - closes[index - 1]
        gain = change if change > 0 else Decimal(0)
        loss = -change if change < 0 else Decimal(0)
        avg_gain = (avg_gain * Decimal(period - 1) + gain) / Decimal(period)
        avg_loss = (avg_loss * Decimal(period - 1) + loss) / Decimal(period)
        out[index] = _value(avg_gain, avg_loss)
    return out


def macd_hist(closes: Sequence[Decimal]) -> Optional[Decimal]:
    if len(closes) < 35:
        return None
    fast = ema(closes, 12)
    slow = ema(closes, 26)
    macd: List[Decimal] = []
    for index in range(len(closes)):
        if fast[index] is not None and slow[index] is not None:
            macd.append(fast[index] - slow[index])
    if len(macd) < 9:
        return None
    signal = ema(macd, 9)
    if signal[-1] is None:
        return None
    return macd[-1] - signal[-1]


def supertrend(highs: Sequence[Decimal], lows: Sequence[Decimal],
               closes: Sequence[Decimal], period: int = 10,
               multiplier: Decimal = Decimal("2.0")) -> Optional[bool]:
    if len(closes) < period + 2:
        return None
    atr_series = atr(highs, lows, closes, period)
    upper: List[Optional[Decimal]] = [None] * len(closes)
    lower: List[Optional[Decimal]] = [None] * len(closes)
    trend: List[Optional[bool]] = [None] * len(closes)
    started = False
    for index in range(len(closes)):
        if atr_series[index] is None:
            continue
        mid = (highs[index] + lows[index]) / Decimal(2)
        raw_upper = mid + multiplier * atr_series[index]
        raw_lower = mid - multiplier * atr_series[index]
        if not started:
            upper[index], lower[index] = raw_upper, raw_lower
            trend[index] = True
            started = True
            continue
        previous_upper = upper[index - 1]
        previous_lower = lower[index - 1]
        upper[index] = (min(raw_upper, previous_upper)
                        if previous_upper is not None else raw_upper)
        lower[index] = (max(raw_lower, previous_lower)
                        if previous_lower is not None else raw_lower)
        if closes[index] > (previous_upper if previous_upper is not None else raw_upper):
            trend[index] = True
        elif closes[index] < (previous_lower if previous_lower is not None else raw_lower):
            trend[index] = False
        else:
            trend[index] = trend[index - 1] if trend[index - 1] is not None else True
    return trend[-1]


def _percentile_rank(values: Sequence[Decimal], current: Decimal) -> Decimal:
    if len(values) < 2:
        return Decimal(0)
    less = sum(1 for value in values if value < current)
    return min(Decimal(100), max(
        Decimal(0), Decimal(100) * Decimal(less) / Decimal(len(values) - 1)))


def _vwap(bars: Sequence[regimes.Bar]) -> Optional[int]:
    if not bars:
        return None
    last_day = _utc(bars[-1].candle_open_at).date()
    numerator = Decimal(0)
    denominator = Decimal(0)
    for bar in bars:
        if _utc(bar.candle_open_at).date() != last_day:
            continue
        typical = (bar.high + bar.low + bar.close) / Decimal(3)
        numerator += typical * bar.volume
        denominator += bar.volume
    if denominator <= 0:
        return None
    return int((numerator / denominator).quantize(Decimal("1")))


def _parkinson_series(bars: Sequence[regimes.Bar],
                      window: int = RV_WINDOW) -> List[Optional[Decimal]]:
    out: List[Optional[Decimal]] = [None] * len(bars)
    if len(bars) < window:
        return out
    log2 = Decimal(2).ln()
    annual = Decimal(365 * 24 * 12)
    factor = annual.sqrt() / (Decimal(4) * log2).sqrt()
    for end in range(window - 1, len(bars)):
        total = Decimal(0)
        valid = True
        for bar in bars[end - window + 1:end + 1]:
            if bar.low <= 0 or bar.high <= 0:
                valid = False
                break
            ratio = bar.high / bar.low
            total += ratio.ln() ** 2
        if valid:
            out[end] = (total / Decimal(window)).sqrt() * factor
    return out


def _utc(stamp: str) -> dt.datetime:
    text = stamp[:-1] + "+00:00" if stamp.endswith("Z") else stamp
    parsed = dt.datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def build_view(bars: Sequence[regimes.Bar], regime_id: Optional[str] = None,
               nearest_expiry_hours: Optional[int] = None) -> Optional[MarketView]:
    """Build one synchronized view from closed five-minute bars.

    Returns ``None`` when the warm-up, any required indicator or the bar shape
    is invalid. The caller must treat ``None`` as "no trigger" and skip.
    """
    if len(bars) < WARMUP_BARS:
        return None
    try:
        ordered = sorted(bars, key=lambda bar: bar.candle_open_at)
        if len({bar.candle_open_at for bar in ordered}) != len(ordered):
            return None
        if any(not bar.valid() for bar in ordered):
            return None
        rolling = ordered[-regimes.MAX_BARS:]
        features = regimes.compute_features(rolling)
        if features is None:
            return None

        closes = [bar.close for bar in rolling]
        highs = [bar.high for bar in rolling]
        lows = [bar.low for bar in rolling]
        volumes = [bar.volume for bar in rolling]
        ema9 = ema(closes, 9)
        ema50 = ema(closes, 50)
        ema200 = ema(closes, 200)
        sma20 = sma(closes, 20)
        atr_series = atr(highs, lows, closes, 14)
        rsi_series = rsi(closes, 14)
        macd = macd_hist(closes)
        trend = supertrend(highs, lows, closes)
        rv_series = _parkinson_series(rolling)
        clean_rv = [value for value in rv_series if value is not None]
        rv_pct = (_percentile_rank(clean_rv[-PERCENT_WINDOW:], clean_rv[-1])
                  if clean_rv else None)

        required = (ema9[-1], ema50[-1], sma20[-1], atr_series[-1],
                    atr_series[-6], features.bb_upper, features.bb_lower,
                    features.bbw, features.kc_upper, features.kc_lower,
                    features.volume_sma20)
        if not _finite(*required):
            return None
        if features.bb_upper <= features.bb_lower:
            return None
        percent_b = ((features.close - features.bb_lower)
                     / (features.bb_upper - features.bb_lower))

        last_stamp = _utc(rolling[-1].candle_open_at)
        day_bars = [bar for bar in rolling
                    if _utc(bar.candle_open_at).date() == last_stamp.date()]
        days = sorted({_utc(bar.candle_open_at).date() for bar in rolling})[-3:]
        three_day = [bar for bar in rolling
                     if _utc(bar.candle_open_at).date() in days]
        swing = rolling[-10:]
        if not day_bars or not three_day or not swing:
            return None

        minutes = last_stamp.hour * 60 + last_stamp.minute
        return MarketView(
            close_micro_usdt=int(features.close),
            ema9=ema9[-1], ema20=features.ema_20, ema50=ema50[-1],
            sma20=sma20[-1], slope=features.ema_slope,
            adx=features.adx, plus_di=features.plus_di,
            minus_di=features.minus_di, atr14=features.atr_14,
            atr_prev5=atr_series[-6], atr_pct=features.atr_percentile,
            macd_hist=macd, rsi14=_last(rsi_series),
            vwap_micro_usdt=_vwap(rolling), supertrend_up=trend,
            bb_upper=features.bb_upper, bb_lower=features.bb_lower,
            percent_b=percent_b, bbw=features.bbw,
            bbw_rank=features.bbw_percentile, rv_pct=rv_pct,
            kc_upper=features.kc_upper, kc_lower=features.kc_lower,
            volume=features.volume, vol_sma20=features.volume_sma20,
            regime_id=regime_id, minutes_from_epoch_open=minutes,
            bars=len(rolling),
            day_high_micro_usdt=int(max(bar.high for bar in day_bars)),
            day_low_micro_usdt=int(min(bar.low for bar in day_bars)),
            three_day_high_micro_usdt=int(max(bar.high for bar in three_day)),
            three_day_low_micro_usdt=int(min(bar.low for bar in three_day)),
            swing_high_micro_usdt=int(max(bar.high for bar in swing)),
            swing_low_micro_usdt=int(min(bar.low for bar in swing)),
            nearest_expiry_hours=nearest_expiry_hours,
            rsi_prev=rsi_series[-2] if len(rsi_series) > 1 else None,
            ema200=ema200[-1] if ema200 and ema200[-1] is not None else None,
            close_prev_micro_usdt=int(rolling[-2].close)
            if len(rolling) > 1 else int(features.close),
            candle_open_at=rolling[-1].candle_open_at,
        )
    except (InvalidOperation, ValueError, TypeError, ZeroDivisionError):
        return None


__all__ = [
    "UTC", "WARMUP_BARS", "MarketView", "build_view", "ema", "sma", "atr",
    "rsi", "macd_hist", "supertrend",
]
