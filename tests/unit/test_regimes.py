"""Deterministic fixture tests for the frozen G0–G7 regime waterfall."""
from __future__ import annotations

import unittest
from decimal import Decimal

from app.domain import regimes as rg

D = Decimal


def make_bars(kind: str, count: int = 220):
    bars = []
    for index in range(count):
        if kind == "flat":
            close = D(100)
            high, low, volume = D(101), D(99), D(100)
        elif kind == "bull":
            close = D(100) + D(index) * D("0.5")
            high, low, volume = close + D(1), close - D(1), D(100)
        elif kind == "bear":
            close = D(300) - D(index) * D("0.5")
            high, low, volume = close + D(1), close - D(1), D(100)
        else:
            raise ValueError(kind)
        bars.append(rg.Bar(
            candle_open_at="2026-01-{0:02d}T{1:02d}:{2:02d}:00Z".format(
                1 + index // 1440, (index // 60) % 24, index % 60),
            open=close, high=high, low=low, close=close, volume=volume))
    return bars


def features(**overrides) -> rg.RegimeFeatures:
    values = dict(
        close=D(100), ema_20=D(100), ema_slope=D(0),
        adx=D(15), plus_di=D(0), minus_di=D(0),
        atr_14=D(10), atr_percentile=D(50),
        bb_upper=D(101), bb_lower=D(99), bb_middle=D(100),
        bbw=D(1), bbw_p20=D("0.5"), bbw_p80=D(2), bbw_percentile=D(50),
        prev_bbw=D(1),
        kc_upper=D(102), kc_lower=D(98),
        volume=D(100), volume_sma20=D(100), atr_mean_7d=D(10),
        atr_contracting=False, flat_ma=True, in_squeeze=False,
    )
    values.update(overrides)
    return rg.RegimeFeatures(**values)


class WaterfallFeatureTests(unittest.TestCase):
    def test_g1_contraction_squeeze(self):
        result = rg.classify_features(features(
            in_squeeze=True, bbw=D("0.2"), bbw_p20=D("0.5"),
            atr_contracting=True))
        self.assertEqual(result, ("REG-06", "G1"))

    def test_g2_expansion_breakout_requires_crossing(self):
        result = rg.classify_features(features(
            bbw=D("2.5"), bbw_p80=D(2), prev_bbw=D("1.9"),
            volume=D(200), volume_sma20=D(100),
            atr_14=D(20), atr_mean_7d=D(10)))
        self.assertEqual(result, ("REG-05", "G2"))

    def test_g2_rejects_level_without_crossing(self):
        result = rg.classify_features(features(
            bbw=D("2.5"), bbw_p80=D(2), prev_bbw=D("2.1"),
            volume=D(200), volume_sma20=D(100),
            atr_14=D(20), atr_mean_7d=D(10)))
        self.assertEqual(result, (None, "G7"))

    def test_g3_strong_bull(self):
        result = rg.classify_features(features(
            adx=D(30), plus_di=D(20), minus_di=D(5),
            close=D(105), ema_20=D(100), ema_slope=D(1)))
        self.assertEqual(result, ("REG-01", "G3"))

    def test_g4_strong_bear(self):
        result = rg.classify_features(features(
            adx=D(30), plus_di=D(5), minus_di=D(20),
            close=D(95), ema_20=D(100), ema_slope=D(-1)))
        self.assertEqual(result, ("REG-02", "G4"))

    def test_g5_low_vol_range(self):
        result = rg.classify_features(features(
            adx=D(15), atr_percentile=D(20), flat_ma=True))
        self.assertEqual(result, ("REG-03", "G5"))

    def test_g6_high_vol_range(self):
        result = rg.classify_features(features(
            adx=D(15), atr_percentile=D(80), flat_ma=False))
        self.assertEqual(result, ("REG-04", "G6"))

    def test_g7_unclassified_is_fail_closed(self):
        result = rg.classify_features(features(
            adx=D(15), atr_percentile=D(50), flat_ma=False))
        self.assertEqual(result, (None, "G7"))


class EvaluationTests(unittest.TestCase):
    def test_warmup_below_160_returns_g0(self):
        result = rg.evaluate_regime(make_bars("flat", 159))
        self.assertIsNone(result.regime_id)
        self.assertEqual(result.regime_name, rg.INSUFFICIENT)
        self.assertEqual(result.gate_matched, "G0")
        self.assertEqual(result.bar_count, 159)

    def test_flat_market_is_low_vol_range(self):
        result = rg.evaluate_regime(make_bars("flat"))
        self.assertEqual(result.regime_id, "REG-03")
        self.assertEqual(result.regime_name, "LOW_VOL_RANGEBOUND")
        self.assertEqual(result.gate_matched, "G5")

    def test_bull_trend_is_reg01(self):
        result = rg.evaluate_regime(make_bars("bull"))
        self.assertEqual(result.regime_id, "REG-01")
        self.assertGreater(result.plus_di, result.minus_di)
        self.assertGreater(result.ema_slope, 0)

    def test_bear_trend_is_reg02(self):
        result = rg.evaluate_regime(make_bars("bear"))
        self.assertEqual(result.regime_id, "REG-02")
        self.assertGreater(result.minus_di, result.plus_di)
        self.assertLess(result.ema_slope, 0)

    def test_feed_latency_guard(self):
        result = rg.evaluate_regime(
            make_bars("flat"), feed_latency_ms=rg.FEED_LATENCY_LIMIT_MS + 1)
        self.assertEqual(result.gate_matched, "G0")
        self.assertIsNone(result.regime_id)

    def test_invalid_ohlc_fails_closed(self):
        bars = make_bars("flat")
        bars[-1] = rg.Bar(
            bars[-1].candle_open_at, D(100), D(90), D(95), D(100), D(100))
        result = rg.evaluate_regime(bars)
        self.assertEqual(result.gate_matched, "G0")
        self.assertIsNone(result.regime_id)

    def test_duplicate_bar_time_fails_closed(self):
        bars = make_bars("flat")
        bars[-1] = rg.Bar(
            bars[-2].candle_open_at, bars[-1].open, bars[-1].high,
            bars[-1].low, bars[-1].close, bars[-1].volume)
        result = rg.evaluate_regime(bars)
        self.assertEqual(result.gate_matched, "G0")

    def test_rolling_window_is_capped_at_2016_bars(self):
        bars = make_bars("flat", 2200)
        result = rg.evaluate_regime(bars)
        self.assertEqual(result.bar_count, rg.MAX_BARS)


if __name__ == "__main__":
    unittest.main()
