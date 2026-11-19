"""Canonical G0–G7 crypto regime classifier.

Frozen against ``MARKET_REGIMES.md`` version ``1.2.0-LOCKED``:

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
CLASSIFIED = "CLASSIFIED"


@dataclass(frozen=True)
class RegimeDiagnostic:
    """Why a classification is unavailable, and what to do about it.

    Observational only: it never changes the regime, the gate, eligibility or
    dispatch. It exists so an operator is told the missing input and the
    remedy instead of a bare ``INSUFFICIENT_DATA``.
    """
    code: str
    missing: Tuple[str, ...]
    detail: str
    action: str

    def as_dict(self) -> Dict[str, object]:
        return {
            "code": self.code,
            "missing": list(self.missing),
            "detail": self.detail,
            "action": self.action,
        }


def _classified() -> RegimeDiagnostic:
    return RegimeDiagnostic(
        CLASSIFIED, (), "A G1–G6 rule matched on the latest closed bar.", "")


def _bars_eta(count: int) -> str:
    minutes = max(0, count) * BAR_SECONDS // 60
    hours, rest = divmod(minutes, 60)
    if hours and rest:
        return "{0}h {1}m".format(hours, rest)
    if hours:
        return "{0}h".format(hours)
    return "{0}m".format(rest)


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
    diagnostic: Optional[RegimeDiagnostic] = None


def _insufficient(bar_count: int, diagnostic: RegimeDiagnostic) -> RegimeEvaluation:
    return RegimeEvaluation(
        regime_id=None,
        regime_name=INSUFFICIENT,
        gate_matched="G0" if diagnostic.code not in ("NO_MATCH",) else "G7",
        bar_count=bar_count,
        adx=None, plus_di=None, minus_di=None, ema_20=None, ema_slope=None,
        atr_14=None, atr_percentile=None, bbw_percentile=None,
        in_squeeze=False,
        diagnostic=diagnostic)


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
    features, _missing = compute_features_with_missing(bars)
    return features


def compute_features_with_missing(
        bars: Sequence[Bar]) -> Tuple[Optional[RegimeFeatures], Tuple[str, ...]]:
    """Feature snapshot plus the names of any inputs that were unavailable."""
    if len(bars) < WARMUP_BARS:
        return None, ("warmup_bars",)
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
    required = {
        "ema_20": ema20[last],
        "atr_14": atr14[last],
        "atr_20": atr20[last],
        "plus_di": plus_di[last],
        "minus_di": minus_di[last],
        "adx": adx[last],
        "sma_20": sma20[last],
        "volume_sma_20": volume_sma20[last],
    }
    missing = [name for name, value in required.items()
               if value is None or not value.is_finite()]
    if missing:
        return None, tuple(missing)
    if len(atr14) < 6 or atr14[last - 5] is None:
        return None, ("atr_14_history",)
    if ema20[last - 4] is None:
        return None, ("ema_20_history",)

    atr_population = [value for value in atr14 if value is not None]
    if len(atr_population) < MIN_ATR_SAMPLES:
        return None, ("atr_percentile_population",)
    if len(bbw_series) < 2:
        return None, ("bbw_history",)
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
    ), ()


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


def _number(value: Optional[Decimal]) -> str:
    return "—" if value is None else "{0:.1f}".format(value)


def no_match_diagnostic(features: RegimeFeatures) -> RegimeDiagnostic:
    """Explain why G1–G6 did not match, with the nearest failing condition."""
    adx = features.adx
    atr = features.atr_percentile
    if adx < Decimal(20):
        if Decimal(35) <= atr <= Decimal(65):
            return RegimeDiagnostic(
                "NO_MATCH",
                ("range_definition",),
                "ADX {0} is below 20, but ATR percentile {1} sits inside the "
                "35–65 transition band.".format(_number(adx), _number(atr)),
                "The 35–65 band is intentionally unclassified. Wait for the "
                "ATR percentile to leave the band, or for a trend or breakout "
                "rule to fire; entries stay blocked meanwhile.")
        if not features.flat_ma:
            return RegimeDiagnostic(
                "NO_MATCH",
                ("flat_moving_averages",),
                "ADX {0} and ATR percentile {1} qualify for a range, but the "
                "EMA20 is not flat.".format(_number(adx), _number(atr)),
                "REG-03 requires flat moving averages. Wait for consolidation "
                "or for a directional rule to fire.")
        return RegimeDiagnostic(
            "NO_MATCH",
            ("regime_conditions",),
            "ADX {0} and ATR percentile {1} match no frozen rule.".format(
                _number(adx), _number(atr)),
            "No action is required; the next closed bar is evaluated.")
    if adx < Decimal(25):
        return RegimeDiagnostic(
            "NO_MATCH",
            ("trend_strength",),
            "ADX {0} sits in the 20–25 dead zone: too weak for a trend rule "
            "(ADX ≥ 25) and too strong for a range rule (ADX < 20).".format(
                _number(adx)),
            "Wait for ADX to leave the 20–25 band. This is a fail-closed "
            "transition, not missing data.")
    unmet: List[str] = []
    if features.plus_di - features.minus_di < Decimal(7) and \
            features.minus_di - features.plus_di < Decimal(7):
        unmet.append("directional spread +DI/−DI below 7")
    if not (features.close > features.ema_20 or features.close < features.ema_20):
        unmet.append("close sits exactly on EMA20")
    if features.ema_slope == 0:
        unmet.append("EMA20 slope is flat")
    return RegimeDiagnostic(
        "NO_MATCH",
        tuple(unmet) or ("trend_conditions",),
        "ADX {0} is trending (≥ 25) but the trend rule is incomplete: "
        "{1}.".format(_number(adx), "; ".join(unmet) or "conditions unmet"),
        "Wait for the directional/spread conditions to align; no trade is "
        "taken on a partial trend.")


def continuity_regime(features: RegimeFeatures) -> Optional[str]:
    """Map a G7 bar to the nearest frozen regime.

    Owner amendment 2.0.0 replaced the hard G7 trading freeze with a declared
    continuity ladder. The frozen G1–G6 waterfall is untouched: this function
    is only consulted when no frozen rule matched. The ladder is deterministic
    and uses the same indicators:

    * ADX >= 20 with +DI > -DI and close above EMA20 -> REG-01;
    * ADX >= 20 with -DI > +DI and close below EMA20 -> REG-02;
    * ADX < 20 and ATR percentile > 65 -> REG-04;
    * otherwise -> REG-03.

    The classification is marked ``CONTINUITY`` in the diagnostic so the UI
    never pretends it was a frozen gate.
    """
    if features.adx >= Decimal(20):
        if (features.plus_di > features.minus_di
                and features.close >= features.ema_20):
            return "REG-01"
        if (features.minus_di > features.plus_di
                and features.close <= features.ema_20):
            return "REG-02"
        return "REG-01" if features.plus_di >= features.minus_di else "REG-02"
    if features.atr_percentile > Decimal(65):
        return "REG-04"
    return "REG-03"


def _continuity_diagnostic(regime_id: str) -> RegimeDiagnostic:
    return RegimeDiagnostic(
        "CONTINUITY", (),
        "No frozen G1–G6 rule matched; continuity ladder selected {0}.".
        format(regime_id),
        "The assessment and the strategy triggers still decide whether any "
        "trade exists. This is classification continuity, not a signal.")


def evaluate_regime(bars: Iterable[Bar],
                    feed_latency_ms: Optional[float] = 0.0,
                    continuity: bool = False) -> RegimeEvaluation:
    """Evaluate the latest closed bar. Invalid/incomplete data returns G0."""
    try:
        ordered = sorted(list(bars), key=lambda bar: bar.candle_open_at)
    except (TypeError, AttributeError):
        return _insufficient(0, RegimeDiagnostic(
            "NO_BARS", ("closed_5m_bars",),
            "The candle ring could not be ordered; no closed bar is usable.",
            "Check the feed and retry on the next closed bar."))
    if not ordered:
        return _insufficient(0, RegimeDiagnostic(
            "NO_BARS", ("closed_5m_bars",),
            "No closed 5-minute bar has been received yet.",
            "Start the engine/feed and wait for the first closed bar "
            "(up to 5 minutes)."))
    unique = {bar.candle_open_at for bar in ordered}
    if len(unique) != len(ordered):
        return _insufficient(len(ordered), RegimeDiagnostic(
            "DUPLICATE_BARS", ("unique_candle_open_at",),
            "{0} duplicate candle open times in {1} bars.".format(
                len(ordered) - len(unique), len(ordered)),
            "The feed replayed a bar. The next closed bar is evaluated; if it "
            "persists, reconnect the public socket."))
    invalid = sum(1 for bar in ordered
                  if not isinstance(bar, Bar) or not bar.valid())
    if invalid:
        return _insufficient(len(ordered), RegimeDiagnostic(
            "INVALID_BARS", ("valid_ohlcv",),
            "{0} of {1} bars are malformed (non-finite or OHLC-inconsistent)."
            .format(invalid, len(ordered)),
            "Reject the malformed rows; 7-day hydration retries them on the "
            "next sweep."))
    if feed_latency_ms is None or feed_latency_ms > FEED_LATENCY_LIMIT_MS:
        observed = ("unknown" if feed_latency_ms is None
                    else "{0:.1f}s".format(feed_latency_ms / 1000.0))
        return _insufficient(len(ordered), RegimeDiagnostic(
            "FEED_STALLED", ("feed_latency",),
            "Public feed latency is {0}, above the {1:.1f}s gate.".format(
                observed, FEED_LATENCY_LIMIT_MS / 1000.0),
            "Wait for the socket to reconnect or check the network; entries "
            "stay blocked while the feed is stale."))
    rolling = ordered[-MAX_BARS:]
    if len(rolling) < WARMUP_BARS:
        need = WARMUP_BARS - len(rolling)
        return _insufficient(len(rolling), RegimeDiagnostic(
            "WARMUP", ("warmup_bars",),
            "Warm-up is {0}/{1} closed bars; {2} more are needed "
            "(about {3}).".format(len(rolling), WARMUP_BARS, need,
                                  _bars_eta(need)),
            "Hydration or the live feed will fill the ring. No entries until "
            "160 bars are present."))

    features, missing = compute_features_with_missing(rolling)
    if features is None:
        return _insufficient(len(rolling), RegimeDiagnostic(
            "INDICATORS_UNAVAILABLE", missing,
            "Indicators are undefined: {0}.".format(", ".join(missing)),
            "The ring is too short or a price series is flat at zero. Wait for "
            "more closed bars; the next sweep retries."))
    regime_id, gate = classify_features(features)
    if regime_id is None and continuity:
        regime_id = continuity_regime(features)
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
            diagnostic=_continuity_diagnostic(regime_id),
        )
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
            diagnostic=no_match_diagnostic(features),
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
        diagnostic=_classified(),
    )


__all__ = [
    "MAX_BARS", "WARMUP_BARS", "MIN_ATR_SAMPLES", "BAR_SECONDS",
    "FEED_LATENCY_LIMIT_MS", "REGIME_NAMES", "INSUFFICIENT", "CLASSIFIED",
    "Bar", "RegimeDiagnostic", "RegimeFeatures", "RegimeEvaluation",
    "compute_features", "compute_features_with_missing", "classify_features",
    "no_match_diagnostic", "continuity_regime", "evaluate_regime",
]
