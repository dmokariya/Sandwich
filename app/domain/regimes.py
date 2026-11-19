"""Canonical G0–G7 crypto regime classifier.

Frozen against ``MARKET_REGIMES.md`` version ``1.0.0-LOCKED``:

* strict 7-calendar-day window, capped at 2,016 five-minute bars;
* 160-bar warm-up and 20-sample ATR percentile gate;
* 3-bar EMA slope, not a 1-bar delta;
* G1 requires ATR contraction;
* G2 requires a BBW 80th-percentile crossing;
* G5 is REG-03 (low volatility) and G6 is REG-04 (high volatility);
* no match is ``INSUFFICIENT_DATA`` with ``regime_id = None``.

The evaluator is stateless and deterministic. It uses ``Decimal`` throughout and
never reads a forming bar.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

MAX_BARS = 2016
WARMUP_BARS = 160
MIN_ATR_SAMPLES = 20
BAR_SECONDS = 300
FEED_LATENCY_LIMIT_MS = 5000

REGIME_NAMES: Dict[str, str] = {
    "REG-01": "STRONG_BULL_TREND",
    "REG-02": "STRONG_BEAR_TREND",
    "REG-03": "LOW_VOL_RANGEBOUND",
    "REG-04": "HIGH_VOL_RANGEBOUND",
    "REG-05": "VOLATILITY_EXPANSION_BREAKOUT",
    "REG-06": "VOLATILITY_CONTRACTION_SQUEEZE",
}
INSUFFICIENT = "INSUFFICIENT_DATA"


@dataclass(frozen=True)
class Bar:
    candle_open_at: str
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal

    def valid(self) -> bool:
        try:
            values = (self.open, self.high, self.low, self.close, self.volume)
            if any(not isinstance(value, Decimal) or not value.is_finite()
                   for value in values):
                return False
            if self.volume < 0:
                return False
            return (self.high >= max(self.open, self.close)
                    and self.low <= min(self.open, self.close))
        except (TypeError, InvalidOperation):
            return False


@dataclass(frozen=True)
class RegimeFeatures:
    close: Decimal
    ema_20: Decimal
    ema_slope: Decimal
    adx: Decimal
    plus_di: Decimal
    minus_di: Decimal
    atr_14: Decimal
    atr_percentile: Decimal
    bb_upper: Decimal
    bb_lower: Decimal
    bb_middle: Decimal
    bbw: Decimal
    bbw_p20: Decimal
    bbw_p80: Decimal
    bbw_percentile: Decimal
    prev_bbw: Decimal
    kc_upper: Decimal
    kc_lower: Decimal
    volume: Decimal
    volume_sma20: Decimal
    atr_mean_7d: Decimal
    atr_contracting: bool
    flat_ma: bool
    in_squeeze: bool


@dataclass(frozen=True)
class RegimeEvaluation:
    regime_id: Optional[str]
    regime_name: str
    gate_matched: str
    bar_count: int
    adx: Optional[Decimal]
    plus_di: Optional[Decimal]
    minus_di: Optional[Decimal]
    ema_20: Optional[Decimal]
    ema_slope: Optional[Decimal]
    atr_14: Optional[Decimal]
    atr_percentile: Optional[Decimal]
    bbw_percentile: Optional[Decimal]
    in_squeeze: bool


def _insufficient(bar_count: int) -> RegimeEvaluation:
    return RegimeEvaluation(
        regime_id=None,
        regime_name=INSUFFICIENT,
        gate_matched="G0",
        bar_count=bar_count,
        adx=None, plus_di=None, minus_di=None, ema_20=None, ema_slope=None,
        atr_14=None, atr_percentile=None, bbw_percentile=None,
        in_squeeze=False)


def _sma(values: Sequence[Decimal], period: int) -> List[Optional[Decimal]]:
    out: List[Optional[Decimal]] = [None] * len(values)
    if len(values) < period:
        return out
    running = sum(values[:period], Decimal(0))
    out[period - 1] = running / period
    for index in range(period, len(values)):
        running += values[index] - values[index - period]
        out[index] = running / period
    return out


def _ema(values: Sequence[Decimal], period: int) -> List[Optional[Decimal]]:
    out: List[Optional[Decimal]] = [None] * len(values)
    if len(values) < period:
        return out
    seed = sum(values[:period], Decimal(0)) / period
    out[period - 1] = seed
    alpha = Decimal(2) / (period + 1)
    previous = seed
    for index in range(period, len(values)):
        previous = values[index] * alpha + previous * (1 - alpha)
        out[index] = previous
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


def _wilder_atr(highs: Sequence[Decimal], lows: Sequence[Decimal],
                closes: Sequence[Decimal], period: int) -> List[Optional[Decimal]]:
    trs = _true_ranges(highs, lows, closes)
    out: List[Optional[Decimal]] = [None] * len(closes)
    if len(closes) <= period:
        return out
    first = sum((value for value in trs[1:period + 1]
                 if value is not None), Decimal(0)) / period
    out[period] = first
    for index in range(period + 1, len(closes)):
        out[index] = (out[index - 1] * (period - 1) + trs[index]) / period
    return out


def _adx(highs: Sequence[Decimal], lows: Sequence[Decimal],
         closes: Sequence[Decimal], period: int = 14
         ) -> Tuple[List[Optional[Decimal]], List[Optional[Decimal]],
                    List[Optional[Decimal]]]:
    count = len(closes)
    plus_dm: List[Optional[Decimal]] = [None] * count
    minus_dm: List[Optional[Decimal]] = [None] * count
    trs = _true_ranges(highs, lows, closes)
    for index in range(1, count):
        up = highs[index] - highs[index - 1]
        down = lows[index - 1] - lows[index]
        plus_dm[index] = up if up > down and up > 0 else Decimal(0)
        minus_dm[index] = down if down > up and down > 0 else Decimal(0)

    plus_di: List[Optional[Decimal]] = [None] * count
    minus_di: List[Optional[Decimal]] = [None] * count
    dx: List[Optional[Decimal]] = [None] * count
    if count <= period:
        return plus_di, minus_di, [None] * count

    tr_sum = sum((value for value in trs[1:period + 1]
                  if value is not None), Decimal(0))
    plus_sum = sum((value for value in plus_dm[1:period + 1]
                    if value is not None), Decimal(0))
    minus_sum = sum((value for value in minus_dm[1:period + 1]
                     if value is not None), Decimal(0))

    def _di(total: Decimal, denominator: Decimal) -> Decimal:
        return Decimal(0) if denominator == 0 else Decimal(100) * total / denominator

    plus_di[period] = _di(plus_sum, tr_sum)
    minus_di[period] = _di(minus_sum, tr_sum)
    total_di = plus_di[period] + minus_di[period]
    dx[period] = (Decimal(0) if total_di == 0 else
                  Decimal(100) * abs(plus_di[period] - minus_di[period]) / total_di)

    for index in range(period + 1, count):
        tr_sum = tr_sum - tr_sum / period + (trs[index] or Decimal(0))
        plus_sum = plus_sum - plus_sum / period + (plus_dm[index] or Decimal(0))
        minus_sum = minus_sum - minus_sum / period + (minus_dm[index] or Decimal(0))
        plus_di[index] = _di(plus_sum, tr_sum)
        minus_di[index] = _di(minus_sum, tr_sum)
        total_di = plus_di[index] + minus_di[index]
        dx[index] = (Decimal(0) if total_di == 0 else
                     Decimal(100) * abs(plus_di[index] - minus_di[index]) / total_di)

    adx: List[Optional[Decimal]] = [None] * count
    first_adx_index = period * 2 - 1
    if count <= first_adx_index:
        return plus_di, minus_di, adx
    window = [value for value in dx[period:first_adx_index + 1]
              if value is not None]
    if not window:
        return plus_di, minus_di, adx
    previous = sum(window, Decimal(0)) / len(window)
    adx[first_adx_index] = previous
    for index in range(first_adx_index + 1, count):
        previous = ((previous * (period - 1) + (dx[index] or Decimal(0)))
                    / period)
        adx[index] = previous
    return plus_di, minus_di, adx


def _stddev_pop(values: Sequence[Decimal]) -> Decimal:
    if not values:
        return Decimal(0)
    mean = sum(values, Decimal(0)) / len(values)
    variance = sum(((value - mean) ** 2 for value in values), Decimal(0)) / len(values)
    return variance.sqrt()


def _percentile_rank(values: Sequence[Decimal], current: Decimal) -> Decimal:
    if len(values) < 2:
        return Decimal(0)
    less = sum(1 for value in values if value < current)
    return min(Decimal(100), max(
        Decimal(0), Decimal(100) * less / (len(values) - 1)))


def _percentile(values: Sequence[Decimal], fraction: Decimal) -> Decimal:
    if not values:
        return Decimal(0)
    ordered = sorted(values)
    index = int((len(ordered) - 1) * fraction)
    return ordered[max(0, min(index, len(ordered) - 1))]


def compute_features(bars: Sequence[Bar]) -> Optional[RegimeFeatures]:
    """Compute one completed-bar feature snapshot, or ``None`` if unavailable."""
    if len(bars) < WARMUP_BARS:
        return None
    closes = [bar.close for bar in bars]
    highs = [bar.high for bar in bars]
    lows = [bar.low for bar in bars]
    volumes = [bar.volume for bar in bars]

    ema20 = _ema(closes, 20)
    atr14 = _wilder_atr(highs, lows, closes, 14)
    atr20 = _wilder_atr(highs, lows, closes, 20)
    plus_di, minus_di, adx = _adx(highs, lows, closes, 14)
    sma20 = _sma(closes, 20)
    volume_sma20 = _sma(volumes, 20)

    bbw_series: List[Decimal] = []
    bb_upper = bb_lower = bb_middle = bbw = Decimal(0)
    for index in range(19, len(bars)):
        window = closes[index - 19:index + 1]
        middle = sum(window, Decimal(0)) / 20
        deviation = _stddev_pop(window)
        upper = middle + Decimal(2) * deviation
        lower = middle - Decimal(2) * deviation
        width = (Decimal(0) if middle == 0 else
                 (upper - lower) / middle * Decimal(100))
        bbw_series.append(width)
        if index == len(bars) - 1:
            bb_upper, bb_lower, bb_middle, bbw = upper, lower, middle, width

    last = len(bars) - 1
    required = (ema20[last], atr14[last], atr20[last], plus_di[last],
                minus_di[last], adx[last], sma20[last], volume_sma20[last])
    if any(value is None or not value.is_finite() for value in required):
        return None
    if len(atr14) < 6 or atr14[last - 5] is None or ema20[last - 4] is None:
        return None

    atr_population = [value for value in atr14 if value is not None]
    if len(atr_population) < MIN_ATR_SAMPLES:
        return None
    if len(bbw_series) < 2:
        return None
    atr_percentile = _percentile_rank(atr_population, atr14[last])
    bbw_p20 = _percentile(bbw_series, Decimal("0.20"))
    bbw_p80 = _percentile(bbw_series, Decimal("0.80"))
    bbw_percentile = _percentile_rank(bbw_series, bbw)
    atr_mean = sum(atr_population, Decimal(0)) / len(atr_population)
    kc_middle = ema20[last]
    kc_upper = kc_middle + Decimal("1.5") * atr20[last]
    kc_lower = kc_middle - Decimal("1.5") * atr20[last]
    flat_ma = (Decimal(0) if closes[last] == 0 else
               abs(ema20[last] - ema20[last - 4]) / closes[last] < Decimal("0.001"))
    return RegimeFeatures(
        close=closes[last],
        ema_20=ema20[last],
        ema_slope=(ema20[last] - ema20[last - 4]) / Decimal(3),
        adx=adx[last],
        plus_di=plus_di[last],
        minus_di=minus_di[last],
        atr_14=atr14[last],
        atr_percentile=atr_percentile,
        bb_upper=bb_upper,
        bb_lower=bb_lower,
        bb_middle=bb_middle,
        bbw=bbw,
        bbw_p20=bbw_p20,
        bbw_p80=bbw_p80,
        bbw_percentile=bbw_percentile,
        prev_bbw=bbw_series[-2],
        kc_upper=kc_upper,
        kc_lower=kc_lower,
        volume=volumes[last],
        volume_sma20=volume_sma20[last],
        atr_mean_7d=atr_mean,
        atr_contracting=atr14[last] < atr14[last - 5],
        flat_ma=flat_ma,
        in_squeeze=bb_upper < kc_upper and bb_lower > kc_lower,
    )


def classify_features(features: RegimeFeatures) -> Tuple[Optional[str], str]:
    """Apply the frozen G1–G7 waterfall to one feature snapshot."""
    if (features.in_squeeze
            and features.bbw < features.bbw_p20
            and features.atr_contracting):
        return "REG-06", "G1"
    if (features.bbw >= features.bbw_p80
            and features.prev_bbw < features.bbw_p80
            and features.volume > Decimal("1.5") * features.volume_sma20
            and features.atr_14 > Decimal("1.5") * features.atr_mean_7d):
        return "REG-05", "G2"
    if (features.adx >= Decimal(25)
            and features.plus_di - features.minus_di >= Decimal(7)
            and features.close > features.ema_20
            and features.ema_slope > 0):
        return "REG-01", "G3"
    if (features.adx >= Decimal(25)
            and features.minus_di - features.plus_di >= Decimal(7)
            and features.close < features.ema_20
            and features.ema_slope < 0):
        return "REG-02", "G4"
    if (features.adx < Decimal(20)
            and features.atr_percentile < Decimal(35)
            and features.flat_ma):
        return "REG-03", "G5"
    if features.adx < Decimal(20) and features.atr_percentile > Decimal(65):
        return "REG-04", "G6"
    return None, "G7"


def evaluate_regime(bars: Iterable[Bar],
                    feed_latency_ms: Optional[float] = 0.0) -> RegimeEvaluation:
    """Evaluate the latest closed bar. Invalid/incomplete data returns G0."""
    try:
        ordered = sorted(list(bars), key=lambda bar: bar.candle_open_at)
    except (TypeError, AttributeError):
        return _insufficient(0)
    if not ordered:
        return _insufficient(0)
    if len({bar.candle_open_at for bar in ordered}) != len(ordered):
        return _insufficient(len(ordered))
    if any(not isinstance(bar, Bar) or not bar.valid() for bar in ordered):
        return _insufficient(len(ordered))
    if feed_latency_ms is None or feed_latency_ms > FEED_LATENCY_LIMIT_MS:
        return _insufficient(len(ordered))
    rolling = ordered[-MAX_BARS:]
    if len(rolling) < WARMUP_BARS:
        return _insufficient(len(rolling))

    features = compute_features(rolling)
    if features is None:
        return _insufficient(len(rolling))
    regime_id, gate = classify_features(features)
    if regime_id is None:
        return RegimeEvaluation(
            regime_id=None,
            regime_name=INSUFFICIENT,
            gate_matched=gate,
            bar_count=len(rolling),
            adx=features.adx,
            plus_di=features.plus_di,
            minus_di=features.minus_di,
            ema_20=features.ema_20,
            ema_slope=features.ema_slope,
            atr_14=features.atr_14,
            atr_percentile=features.atr_percentile,
            bbw_percentile=features.bbw_percentile,
            in_squeeze=features.in_squeeze,
        )
    return RegimeEvaluation(
        regime_id=regime_id,
        regime_name=REGIME_NAMES[regime_id],
        gate_matched=gate,
        bar_count=len(rolling),
        adx=features.adx,
        plus_di=features.plus_di,
        minus_di=features.minus_di,
        ema_20=features.ema_20,
        ema_slope=features.ema_slope,
        atr_14=features.atr_14,
        atr_percentile=features.atr_percentile,
        bbw_percentile=features.bbw_percentile,
        in_squeeze=features.in_squeeze,
    )


__all__ = [
    "MAX_BARS", "WARMUP_BARS", "MIN_ATR_SAMPLES", "BAR_SECONDS",
    "FEED_LATENCY_LIMIT_MS", "REGIME_NAMES", "INSUFFICIENT", "Bar",
    "RegimeFeatures", "RegimeEvaluation", "compute_features",
    "classify_features", "evaluate_regime",
]
