"""Directional market-intelligence layer for completed five-minute candles.

The twenty strategy triggers are deliberately narrow. This layer gives every
strategy one shared, structured assessment of the same closed bar so the engine
can distinguish "no signal" from "the market has no direction", and so the
dashboard can explain what the engine saw.

Design rules:

* pure and deterministic — one assessment per (instrument, closed bar);
* ``Decimal`` for every indicator and classification decision;
* no trade is taken from an assessment alone: a strategy trigger, a structural
  contract, the Liquidity Gate, the Sentinel and the execution layer all still
  have to pass;
* the observation list is the explanation, not decoration. Each contribution
  carries a signed integer weight and a human-readable detail.

States: ``BULLISH``, ``BEARISH``, ``NEUTRAL``, ``RANGE``,
``HIGH_VOLATILITY``, ``INSUFFICIENT_DATA``.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

from app.domain import regimes, signals

UTC = dt.timezone.utc
WARMUP_BARS = 160
STRUCTURE_WINDOW = 30
PIVOT_SPAN = 2

BULLISH = "BULLISH"
BEARISH = "BEARISH"
NEUTRAL = "NEUTRAL"
RANGE = "RANGE"
HIGH_VOLATILITY = "HIGH_VOLATILITY"
INSUFFICIENT = "INSUFFICIENT_DATA"
STATES = (BULLISH, BEARISH, NEUTRAL, RANGE, HIGH_VOLATILITY, INSUFFICIENT)

# Score thresholds. A state is a description; it is not an order.
BULL_THRESHOLD = 30
BEAR_THRESHOLD = -30
RANGE_ADX = Decimal(20)


class IntelligenceError(ValueError):
    """Invalid candle input or an unassessable market."""


@dataclass(frozen=True)
class Observation:
    name: str
    weight: int
    detail: str

    def as_dict(self) -> Dict[str, object]:
        return {"name": self.name, "weight": self.weight, "detail": self.detail}


@dataclass(frozen=True)
class DirectionalAssessment:
    instrument_symbol: str
    underlying: str
    candle_open_at: str
    state: str
    confidence: int
    score: int
    observations: Tuple[Observation, ...]
    indicators: Mapping[str, str]
    higher_timeframe: Mapping[str, str] = field(default_factory=dict)
    bars: int = 0
    entry_low_micro_usdt: int = 0
    entry_high_micro_usdt: int = 0
    stop_loss_micro_usdt: int = 0
    target_micro_usdt: int = 0
    reward_risk: str = ""
    evidence_for: Tuple[str, ...] = ()
    evidence_against: Tuple[str, ...] = ()
    compatible_strategies: Tuple[str, ...] = ()

    @property
    def direction(self) -> Optional[str]:
        """Option direction implied by the assessment, or ``None``."""
        if self.state == BULLISH:
            return "CALL"
        if self.state == BEARISH:
            return "PUT"
        return None

    @property
    def directional(self) -> bool:
        return self.state in (BULLISH, BEARISH)

    def compatible(self, states: Sequence[str]) -> bool:
        return self.state in set(states)

    def as_dict(self) -> Dict[str, object]:
        return {
            "instrument_symbol": self.instrument_symbol,
            "underlying": self.underlying,
            "candle_open_at": self.candle_open_at,
            "state": self.state,
            "confidence": self.confidence,
            "score": self.score,
            "direction": self.direction,
            "observations": [item.as_dict() for item in self.observations],
            "indicators": dict(self.indicators),
            "higher_timeframe": dict(self.higher_timeframe),
            "bars": self.bars,
            "entry_zone_micro_usdt": [self.entry_low_micro_usdt,
                                      self.entry_high_micro_usdt],
            "stop_loss_micro_usdt": self.stop_loss_micro_usdt,
            "target_micro_usdt": self.target_micro_usdt,
            "reward_risk": self.reward_risk,
            "evidence_for": list(self.evidence_for),
            "evidence_against": list(self.evidence_against),
            "compatible_strategies": list(self.compatible_strategies),
        }


def _utc(stamp: str) -> dt.datetime:
    text = stamp[:-1] + "+00:00" if stamp.endswith("Z") else stamp
    parsed = dt.datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _int(value: Decimal) -> str:
    return str(int(value.quantize(Decimal("1"))))


def _pct(value: Decimal) -> str:
    return str(value.quantize(Decimal("0.01")))


def _session_vwap(bars: Sequence[regimes.Bar]) -> Optional[Decimal]:
    """VWAP anchored at 00:00 UTC of the latest bar's day."""
    if not bars:
        return None
    day = _utc(bars[-1].candle_open_at).date()
    numerator = Decimal(0)
    denominator = Decimal(0)
    for bar in bars:
        if _utc(bar.candle_open_at).date() != day:
            continue
        typical = (bar.high + bar.low + bar.close) / Decimal(3)
        numerator += typical * bar.volume
        denominator += bar.volume
    if denominator <= 0:
        return None
    return numerator / denominator


def _pivots(bars: Sequence[regimes.Bar]
            ) -> Tuple[List[int], List[int]]:
    """Return indices of confirmed swing highs and swing lows."""
    highs: List[int] = []
    lows: List[int] = []
    span = PIVOT_SPAN
    for index in range(span, len(bars) - span):
        window = bars[index - span:index + span + 1]
        if bars[index].high >= max(bar.high for bar in window):
            highs.append(index)
        if bars[index].low <= min(bar.low for bar in window):
            lows.append(index)
    return highs, lows


def _structure(bars: Sequence[regimes.Bar]) -> Tuple[str, str]:
    """Classify swing structure and return ``(label, detail)``."""
    window = bars[-STRUCTURE_WINDOW:]
    if len(window) < 10:
        return "UNKNOWN", "Not enough bars for swing structure."
    highs, lows = _pivots(window)
    if len(highs) < 2 or len(lows) < 2:
        return "UNKNOWN", "No confirmed swing pair in the window."
    hh = window[highs[-1]].high > window[highs[-2]].high
    hl = window[lows[-1]].low > window[lows[-2]].low
    lh = window[highs[-1]].high < window[highs[-2]].high
    ll = window[lows[-1]].low < window[lows[-2]].low
    if hh and hl:
        return "HH_HL", "Higher high and higher low: bullish structure."
    if lh and ll:
        return "LH_LL", "Lower high and lower low: bearish structure."
    if hh and ll:
        return "EXPANDING", "Higher high and lower low: range expansion."
    if lh and hl:
        return "CONTRACTING", "Lower high and higher low: compression."
    return "MIXED", "Swing structure is not aligned."


def _nearest_levels(bars: Sequence[regimes.Bar]) -> Tuple[str, str]:
    window = bars[-STRUCTURE_WINDOW:]
    highs, lows = _pivots(window)
    close = window[-1].close
    above = [window[index].high for index in highs
             if window[index].high > close]
    below = [window[index].low for index in lows
             if window[index].low < close]
    resistance = min(above) if above else None
    support = max(below) if below else None
    return ("" if support is None else _int(support),
            "" if resistance is None else _int(resistance))


def _buckets(bars: Sequence[regimes.Bar], minutes: int) -> List[regimes.Bar]:
    """Aggregate closed five-minute bars into a higher timeframe."""
    seconds = minutes * 60
    grouped: Dict[int, List[regimes.Bar]] = {}
    for bar in bars:
        stamp = _utc(bar.candle_open_at)
        bucket = int(stamp.timestamp()) // seconds
        grouped.setdefault(bucket, []).append(bar)
    out: List[regimes.Bar] = []
    for bucket in sorted(grouped):
        items = grouped[bucket]
        out.append(regimes.Bar(
            candle_open_at=items[0].candle_open_at,
            open=items[0].open,
            high=max(item.high for item in items),
            low=min(item.low for item in items),
            close=items[-1].close,
            volume=sum((item.volume for item in items), Decimal(0))))
    return out


def _mtf_slope(bars: Sequence[regimes.Bar], minutes: int,
               period: int = 20) -> Optional[Decimal]:
    buckets = _buckets(bars, minutes)
    if len(buckets) < period + 5:
        return None
    closes = [bar.close for bar in buckets]
    series = signals.ema(closes, period)
    if series[-1] is None or series[-6] is None:
        return None
    return series[-1] - series[-6]


def assess(bars: Sequence[regimes.Bar], instrument_symbol: str,
           underlying: str,
           higher_bars: Optional[Sequence[regimes.Bar]] = None
           ) -> DirectionalAssessment:
    """Produce one structured assessment for the latest closed bar.

    ``higher_bars`` is accepted for a caller that already has a higher
    timeframe ring; the built-in 15m/1h aggregation is used otherwise.
    """
    stamp = ""
    try:
        ordered = sorted(bars, key=lambda bar: bar.candle_open_at)
    except (TypeError, AttributeError):
        ordered = []
    if ordered:
        stamp = ordered[-1].candle_open_at
    if len(ordered) < WARMUP_BARS:
        return DirectionalAssessment(
            instrument_symbol=instrument_symbol, underlying=underlying,
            candle_open_at=stamp, state=INSUFFICIENT, confidence=0, score=0,
            observations=(Observation(
                "warmup", 0, "Only {0}/{1} closed bars.".format(
                    len(ordered), WARMUP_BARS)),),
            indicators={}, bars=len(ordered))
    if len({bar.candle_open_at for bar in ordered}) != len(ordered):
        return DirectionalAssessment(
            instrument_symbol=instrument_symbol, underlying=underlying,
            candle_open_at=stamp, state=INSUFFICIENT, confidence=0, score=0,
            observations=(Observation(
                "duplicate_bars", 0, "Duplicate candle open times."),),
            indicators={}, bars=len(ordered))
    if any(not bar.valid() for bar in ordered):
        return DirectionalAssessment(
            instrument_symbol=instrument_symbol, underlying=underlying,
            candle_open_at=stamp, state=INSUFFICIENT, confidence=0, score=0,
            observations=(Observation(
                "invalid_bars", 0, "Malformed OHLCV in the ring."),),
            indicators={}, bars=len(ordered))

    rolling = ordered[-regimes.MAX_BARS:]
    try:
        features = regimes.compute_features(rolling)
        closes = [bar.close for bar in rolling]
        highs = [bar.high for bar in rolling]
        lows = [bar.low for bar in rolling]
        volumes = [bar.volume for bar in rolling]
        ema9_series = signals.ema(closes, 9)
        ema20_series = signals.ema(closes, 20)
        ema50_series = signals.ema(closes, 50)
        ema200_series = signals.ema(closes, 200)
        rsi_series = signals.rsi(closes, 14)
        macd = signals.macd_hist(closes)
    except (InvalidOperation, ValueError, ZeroDivisionError):
        features = None
        ema9_series = ema20_series = ema50_series = ema200_series = []
        rsi_series = []
        macd = None
    required = (features, ema9_series, ema20_series, ema50_series,
                ema200_series, rsi_series)
    if (features is None or not ema9_series or ema9_series[-1] is None
            or ema20_series[-1] is None or ema50_series[-1] is None
            or ema200_series[-1] is None or rsi_series[-1] is None):
        return DirectionalAssessment(
            instrument_symbol=instrument_symbol, underlying=underlying,
            candle_open_at=stamp, state=INSUFFICIENT, confidence=0, score=0,
            observations=(Observation(
                "indicators", 0, "EMA200/RSI/ATR history is not available."),),
            indicators={}, bars=len(rolling))

    close = closes[-1]
    ema9 = ema9_series[-1]
    ema20 = ema20_series[-1]
    ema50 = ema50_series[-1]
    ema200 = ema200_series[-1]
    rsi = rsi_series[-1]
    rsi_prev = rsi_series[-2] if len(rsi_series) > 1 else None
    vwap = _session_vwap(rolling)
    atr = features.atr_14
    atr_pct = features.atr_percentile
    adx = features.adx
    plus_di = features.plus_di
    minus_di = features.minus_di
    volume = volumes[-1]
    vol_sma = features.volume_sma20
    last = rolling[-1]
    previous = rolling[-2] if len(rolling) > 1 else None
    structure, structure_detail = _structure(rolling)
    support, resistance = _nearest_levels(rolling)
    window = rolling[-21:-1]
    prior_high = max(bar.high for bar in window) if window else last.high
    prior_low = min(bar.low for bar in window) if window else last.low
    breakout = close > prior_high
    breakdown = close < prior_low

    observations: List[Observation] = []
    score = 0

    def note(name: str, weight: int, detail: str) -> None:
        nonlocal score
        if weight:
            observations.append(Observation(name, weight, detail))
            score += weight

    if ema9 > ema20 > ema50 > ema200:
        note("ema_stack", 12, "EMA9 > EMA20 > EMA50 > EMA200: full bull stack.")
    elif ema9 < ema20 < ema50 < ema200:
        note("ema_stack", -12, "EMA9 < EMA20 < EMA50 < EMA200: full bear stack.")
    else:
        if ema9 > ema20:
            note("ema_short", 5, "EMA9 is above EMA20.")
        elif ema9 < ema20:
            note("ema_short", -5, "EMA9 is below EMA20.")
        if ema50 > ema200:
            note("ema_long", 4, "EMA50 is above EMA200.")
        else:
            note("ema_long", -4, "EMA50 is below EMA200.")

    ema20_prev5 = ema20_series[-6] if len(ema20_series) > 5 else None
    if ema20_prev5 is not None:
        slope = ema20 - ema20_prev5
        if slope > 0:
            note("ema20_slope", 6, "EMA20 is rising over five bars.")
        elif slope < 0:
            note("ema20_slope", -6, "EMA20 is falling over five bars.")

    if _finite(macd):
        note("macd", 8 if macd > 0 else -8,
             "MACD histogram is {0}.".format("positive" if macd > 0
                                             else "negative"))
    if rsi is not None:
        if Decimal(55) <= rsi <= Decimal(70):
            note("rsi", 6, "RSI14 {0} in the bullish momentum band.".format(_pct(rsi)))
        elif Decimal(30) <= rsi <= Decimal(45):
            note("rsi", -6, "RSI14 {0} in the bearish momentum band.".format(_pct(rsi)))
        elif rsi > Decimal(75):
            note("rsi_overbought", -3, "RSI14 {0} is overbought.".format(_pct(rsi)))
        elif rsi < Decimal(25):
            note("rsi_oversold", 3, "RSI14 {0} is oversold; reversal risk.".format(_pct(rsi)))
        if rsi_prev is not None:
            if rsi > rsi_prev and rsi < Decimal(50):
                note("rsi_turn", 3, "RSI14 is turning up from below 50.")
            elif rsi < rsi_prev and rsi > Decimal(50):
                note("rsi_turn", -3, "RSI14 is turning down from above 50.")

    if adx >= Decimal(25):
        if plus_di > minus_di:
            note("adx", 10, "ADX {0} with +DI above -DI.".format(_pct(adx)))
        elif minus_di > plus_di:
            note("adx", -10, "ADX {0} with -DI above +DI.".format(_pct(adx)))
    elif adx < RANGE_ADX:
        note("adx_range", 0, "ADX {0} is below 20.".format(_pct(adx)))

    if vwap is not None and vwap > 0:
        distance = (close - vwap) / vwap * Decimal(100)
        if distance > 0:
            note("vwap", 6, "Price is {0}% above session VWAP.".format(_pct(distance)))
        elif distance < 0:
            note("vwap", -6, "Price is {0}% below session VWAP.".format(_pct(distance)))

    if structure == "HH_HL":
        note("structure", 8, structure_detail)
    elif structure == "LH_LL":
        note("structure", -8, structure_detail)
    elif structure == "EXPANDING":
        note("structure", 0, structure_detail)

    if breakout:
        note("breakout", 10, "Close broke the prior 20-bar high.")
    elif breakdown:
        note("breakdown", -10, "Close broke the prior 20-bar low.")

    if vol_sma > 0 and volume > Decimal("1.5") * vol_sma:
        weight = 4 if close >= last.open else -4
        note("volume_expansion", weight,
             "Volume is {0}x the 20-bar average.".format(
                 _pct(volume / vol_sma)))
    elif vol_sma > 0 and volume < Decimal("0.6") * vol_sma:
        note("volume_contraction", 0,
             "Volume is {0}x the 20-bar average.".format(
                 _pct(volume / vol_sma)))

    body = abs(last.close - last.open)
    span = max(last.high - last.low, Decimal("0.000001"))
    upper_wick = last.high - max(last.open, last.close)
    lower_wick = min(last.open, last.close) - last.low
    if body / span > Decimal("0.65"):
        note("candle_body", 3 if last.close > last.open else -3,
             "Directional body is {0}% of the range.".format(
                 _pct(body / span * Decimal(100))))
    if lower_wick > body * Decimal(2) and last.close >= last.open:
        note("lower_wick", 3, "Long lower wick: demand rejection.")
    if upper_wick > body * Decimal(2) and last.close <= last.open:
        note("upper_wick", -3, "Long upper wick: supply rejection.")

    mtf: Dict[str, str] = {}
    agreements = 0
    for minutes in (15, 60):
        slope = _mtf_slope(rolling, minutes, 20)
        if slope is None:
            mtf["m{0}".format(minutes)] = "UNKNOWN"
            continue
        mtf["m{0}".format(minutes)] = "UP" if slope > 0 else (
            "DOWN" if slope < 0 else "FLAT")
        if slope > 0:
            agreements += 1
        elif slope < 0:
            agreements -= 1
    five_up = ema20_prev5 is not None and ema20 > ema20_prev5
    if agreements == 2 and five_up:
        note("mtf", 10, "15m and 1h trend agree with the 5m trend (up).")
    elif agreements == -2 and not five_up:
        note("mtf", -10, "15m and 1h trend agree with the 5m trend (down).")
    elif abs(agreements) == 1:
        note("mtf_partial", 3 if agreements > 0 else -3,
             "One higher timeframe agrees with the 5m direction.")
    else:
        note("mtf_conflict", 0, "Higher timeframes disagree or are flat.")

    score = max(-100, min(100, score))
    atr_ratio = (atr / close) if close > 0 else Decimal(0)
    high_vol = (atr_pct >= Decimal(85)
                or atr_ratio >= Decimal("0.03")
                or (features.bbw_percentile >= Decimal(90)
                    and adx < Decimal(25)))
    if high_vol:
        state = HIGH_VOLATILITY
    elif score >= BULL_THRESHOLD:
        state = BULLISH
    elif score <= BEAR_THRESHOLD:
        state = BEARISH
    elif adx < RANGE_ADX and abs(score) < BULL_THRESHOLD:
        state = RANGE
    else:
        state = NEUTRAL

    indicators = {
        "close_micro_usdt": _int(close),
        "ema9_micro_usdt": _int(ema9),
        "ema20_micro_usdt": _int(ema20),
        "ema50_micro_usdt": _int(ema50),
        "ema200_micro_usdt": _int(ema200),
        "vwap_micro_usdt": "" if vwap is None else _int(vwap),
        "rsi14": _pct(rsi),
        "rsi_prev": "" if rsi_prev is None else _pct(rsi_prev),
        "adx": _pct(adx),
        "plus_di": _pct(plus_di),
        "minus_di": _pct(minus_di),
        "atr14_micro_usdt": _int(atr),
        "atr_percentile": _pct(atr_pct),
        "bb_upper_micro_usdt": _int(features.bb_upper),
        "bb_lower_micro_usdt": _int(features.bb_lower),
        "bbw": _pct(features.bbw),
        "bbw_percentile": _pct(features.bbw_percentile),
        "volume": _int(volume),
        "volume_sma20": _int(vol_sma),
        "body_ratio": _pct(body / span),
        "upper_wick_micro_usdt": _int(upper_wick),
        "lower_wick_micro_usdt": _int(lower_wick),
        "structure": structure,
        "support_micro_usdt": support,
        "resistance_micro_usdt": resistance,
        "prior_high_micro_usdt": _int(prior_high),
        "prior_low_micro_usdt": _int(prior_low),
        "breakout": "1" if breakout else "0",
        "breakdown": "1" if breakdown else "0",
        "mtf_agreement": str(agreements),
        "last_bar": last.candle_open_at,
        "prev_bar": "" if previous is None else previous.candle_open_at,
    }
    atr_value = max(1, int(atr.to_integral_value(rounding="ROUND_HALF_UP")))
    if state == BULLISH:
        entry_low = int(close) - atr_value // 4
        entry_high = int(close) + atr_value // 10
        stop_loss = int(close) - (3 * atr_value) // 2
        target = int(close) + 3 * atr_value
    elif state == BEARISH:
        entry_low = int(close) - atr_value // 10
        entry_high = int(close) + atr_value // 4
        stop_loss = int(close) + (3 * atr_value) // 2
        target = max(1, int(close) - 3 * atr_value)
    else:
        entry_low = int(features.bb_lower)
        entry_high = int(features.bb_upper)
        stop_loss = max(1, int(features.bb_lower) - atr_value // 2)
        target = int(features.bb_upper) + atr_value // 2
    risk = abs(int(close) - stop_loss)
    reward = abs(target - int(close))
    rr = str(Decimal(reward) / Decimal(risk)) if risk > 0 else ""
    supporting = []
    contradictory = []
    for item in observations:
        bullish_weight = item.weight > 0
        if state == BEARISH:
            bullish_weight = item.weight < 0
        if item.weight == 0:
            continue
        (supporting if bullish_weight else contradictory).append(item.name)
    try:
        from app.domain import strategies as strategy_register
        compatible = tuple(
            spec.strategy_id for spec in strategy_register.STRATEGIES
            if (not spec.assessment_states or state in spec.assessment_states)
            and (not spec.requires_direction
                 or state in (BULLISH, BEARISH)))
    except Exception:
        compatible = ()
    return DirectionalAssessment(
        instrument_symbol=instrument_symbol, underlying=underlying,
        candle_open_at=stamp, state=state, confidence=abs(score),
        score=score, observations=tuple(observations),
        indicators=indicators, higher_timeframe=mtf, bars=len(rolling),
        entry_low_micro_usdt=entry_low, entry_high_micro_usdt=entry_high,
        stop_loss_micro_usdt=stop_loss, target_micro_usdt=target,
        reward_risk=rr, evidence_for=tuple(supporting),
        evidence_against=tuple(contradictory),
        compatible_strategies=compatible)


def _finite(value: Optional[Decimal]) -> bool:
    return value is not None and value.is_finite()


def atr_stop_fraction(assessment: DirectionalAssessment,
                      floor: Decimal = Decimal("0.003"),
                      ceiling: Decimal = Decimal("0.020")) -> Decimal:
    """ATR-derived stop distance as a fraction of price, bounded.

    Used by direct (perp/spot) execution. The bound is explicit so a quiet or
    violent bar cannot create an unbounded stop. It is an approximation, not an
    exchange measurement, and the caller stores it on the position.
    """
    try:
        close = Decimal(str(assessment.indicators.get("close_micro_usdt", "0")))
        atr = Decimal(str(assessment.indicators.get("atr14_micro_usdt", "0")))
    except (InvalidOperation, TypeError, ValueError):
        return floor
    if close <= 0 or atr <= 0:
        return floor
    fraction = atr / close
    return max(floor, min(ceiling, fraction))


__all__ = [
    "UTC", "WARMUP_BARS", "BULLISH", "BEARISH", "NEUTRAL", "RANGE",
    "HIGH_VOLATILITY", "INSUFFICIENT", "STATES", "BULL_THRESHOLD",
    "BEAR_THRESHOLD", "IntelligenceError", "Observation",
    "DirectionalAssessment", "assess", "atr_stop_fraction",
]
