"""Unit tests for the directional market-intelligence layer."""
from __future__ import annotations

import unittest
from decimal import Decimal

from app.domain import intelligence, regimes

D = Decimal


def bars(kind: str, count: int = 320) -> list:
    out = []
    price = D(100)
    for index in range(count):
        if kind == "bull":
            close = D(100) + D(index) * D("0.25")
            high, low = close + D("0.4"), close - D("0.2")
            volume = D(120) if index % 7 == 0 else D(100)
        elif kind == "bear":
            close = D(200) - D(index) * D("0.25")
            high, low = close + D("0.2"), close - D("0.4")
            volume = D(120) if index % 7 == 0 else D(100)
        elif kind == "range":
            close = D("100")
            high, low = D("100.5"), D("99.5")
            open_price = D("100")
            volume = D(100)
        elif kind == "volatile":
            close = D(100) + (D(3) if index % 2 == 0 else D(-3))
            high, low = close + D(4), close - D(4)
            volume = D(400) if index % 3 == 0 else D(100)
        else:
            raise ValueError(kind)
        out.append(regimes.Bar(
            candle_open_at="2026-11-{0:02d}T{1:02d}:{2:02d}:00Z".format(
                1 + (index * 5) // 1440, ((index * 5) // 60) % 24,
                (index * 5) % 60),
            open=(open_price if kind == "range" else close - D("0.1")),
            high=high, low=low, close=close, volume=volume))
    return out


class AssessmentTests(unittest.TestCase):
    def test_insufficient_data_is_explicit(self):
        result = intelligence.assess(bars("bull", 80), "BTCUSD", "BTC")
        self.assertEqual(result.state, intelligence.INSUFFICIENT)
        self.assertEqual(result.confidence, 0)
        self.assertEqual(result.direction, None)

    def test_bullish_assessment_has_direction_and_contributions(self):
        result = intelligence.assess(bars("bull"), "BTCUSD", "BTC")
        self.assertEqual(result.state, intelligence.BULLISH)
        self.assertEqual(result.direction, "CALL")
        self.assertGreater(result.confidence, 0)
        names = {item.name for item in result.observations}
        self.assertIn("ema_stack", names)
        self.assertGreater(result.score, 0)

    def test_bearish_assessment(self):
        result = intelligence.assess(bars("bear"), "ETHUSD", "ETH")
        self.assertEqual(result.state, intelligence.BEARISH)
        self.assertEqual(result.direction, "PUT")
        self.assertLess(result.score, 0)

    def test_range_and_high_volatility_states_are_distinct(self):
        quiet = intelligence.assess(bars("range"), "SOLUSD", "SOL")
        self.assertEqual(quiet.state, intelligence.RANGE)
        volatile = intelligence.assess(bars("volatile"), "XRPUSD", "XRP")
        self.assertEqual(volatile.state, intelligence.HIGH_VOLATILITY)

    def test_every_assessment_explains_itself(self):
        result = intelligence.assess(bars("bull"), "BTCUSD", "BTC")
        self.assertTrue(result.observations)
        for item in result.observations:
            self.assertTrue(item.name)
            self.assertTrue(item.detail)
            self.assertIsInstance(item.weight, int)
        self.assertIn("atr14_micro_usdt", result.indicators)
        self.assertIn("m15", result.higher_timeframe)
        self.assertGreater(result.entry_high_micro_usdt, 0)
        self.assertGreater(result.stop_loss_micro_usdt, 0)
        self.assertGreater(result.target_micro_usdt, 0)
        self.assertTrue(result.reward_risk)
        self.assertTrue(result.compatible_strategies)

    def test_duplicate_or_invalid_bars_fail_closed(self):
        duplicate = bars("bull")
        duplicate[-1] = regimes.Bar(
            duplicate[-2].candle_open_at, duplicate[-1].open,
            duplicate[-1].high, duplicate[-1].low, duplicate[-1].close,
            duplicate[-1].volume)
        self.assertEqual(
            intelligence.assess(duplicate, "BTCUSD", "BTC").state,
            intelligence.INSUFFICIENT)

    def test_atr_stop_is_bounded(self):
        result = intelligence.assess(bars("bull"), "BTCUSD", "BTC")
        fraction = intelligence.atr_stop_fraction(result)
        self.assertGreaterEqual(fraction, D("0.003"))
        self.assertLessEqual(fraction, D("0.020"))


if __name__ == "__main__":
    unittest.main()
