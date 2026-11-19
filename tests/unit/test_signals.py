"""Unit tests for the synchronized MarketView and its indicators."""
from __future__ import annotations

import unittest
from decimal import Decimal

from app.domain import regimes
from app.domain import signals


def bars(count=220):
    out = []
    for index in range(count):
        base = 100_000_000 + index * 120_000
        wobble = (index % 7) * 20_000
        close = Decimal(base + wobble)
        out.append(regimes.Bar(
            candle_open_at="2026-11-{0:02d}T{1:02d}:{2:02d}:00.000Z".format(
                1 + index // 288, (index // 12) % 24, (index % 12) * 5),
            open=close - Decimal(30_000),
            high=close + Decimal(60_000),
            low=close - Decimal(60_000),
            close=close,
            volume=Decimal(1_000_000 + index * 1_000)))
    return out


class MarketViewTests(unittest.TestCase):
    def test_view_requires_warmup(self):
        self.assertIsNone(signals.build_view(bars(159)))

    def test_view_is_complete_and_decimal(self):
        view = signals.build_view(bars(220), "REG-01", 12)
        self.assertIsNotNone(view)
        self.assertGreaterEqual(view.bars, 160)
        self.assertIsInstance(view.close_micro_usdt, int)
        for name in ("ema9", "ema20", "ema50", "sma20", "adx", "atr14",
                     "atr_pct", "bb_upper", "bb_lower", "bbw", "bbw_rank",
                     "percent_b", "kc_upper", "kc_lower", "volume",
                     "vol_sma20"):
            self.assertIsInstance(getattr(view, name), Decimal, name)
        self.assertIsNotNone(view.rsi14)
        self.assertGreaterEqual(view.rsi14, 0)
        self.assertLessEqual(view.rsi14, 100)
        self.assertIsNotNone(view.vwap_micro_usdt)
        self.assertIsNotNone(view.supertrend_up)
        self.assertEqual(view.regime_id, "REG-01")
        self.assertEqual(view.nearest_expiry_hours, 12)

    def test_view_is_deterministic(self):
        first = signals.build_view(bars(220), "REG-03", 48)
        second = signals.build_view(bars(220), "REG-03", 48)
        self.assertEqual(first, second)

    def test_indicator_bounds(self):
        view = signals.build_view(bars(220), "REG-01", 1)
        self.assertLessEqual(view.bbw_rank, 100)
        self.assertGreaterEqual(view.bbw_rank, 0)
        self.assertLessEqual(view.atr_pct, 100)
        self.assertGreaterEqual(view.atr_pct, 0)
        self.assertGreater(view.bb_upper, view.bb_lower)
        self.assertGreater(view.atr14, 0)


if __name__ == "__main__":
    unittest.main()
