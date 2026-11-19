"""Unit tests for the declarative technical trigger catalogue."""
from __future__ import annotations

import unittest
from dataclasses import replace
from decimal import Decimal

from app.domain import triggers
from app.domain.signals import MarketView

D = Decimal


def view(**overrides):
    values = dict(
        close_micro_usdt=100_500_000,
        ema9=D("100_000_000"), ema20=D("99_000_000"),
        ema50=D("98_000_000"), sma20=D("99_500_000"),
        slope=D("1"), adx=D("30"), plus_di=D("25"), minus_di=D("10"),
        atr14=D("1_000_000"), atr_prev5=D("900_000"), atr_pct=D("50"),
        macd_hist=D("1"), rsi14=D("65"), vwap_micro_usdt=100_000_000,
        supertrend_up=True, bb_upper=D("101_000_000"),
        bb_lower=D("99_000_000"), percent_b=D("0.5"), bbw=D("2"),
        bbw_rank=D("50"), rv_pct=D("50"), kc_upper=D("102_000_000"),
        kc_lower=D("98_000_000"), volume=D("2_000_000"),
        vol_sma20=D("1_000_000"), regime_id="REG-01",
        minutes_from_epoch_open=120, bars=220,
        day_high_micro_usdt=100_800_000, day_low_micro_usdt=99_800_000,
        three_day_high_micro_usdt=102_000_000,
        three_day_low_micro_usdt=98_000_000,
        swing_high_micro_usdt=100_400_000,
        swing_low_micro_usdt=99_600_000,
        nearest_expiry_hours=48,
    )
    values.update(overrides)
    return MarketView(**values)


class TriggerCatalogueTests(unittest.TestCase):
    def test_all_twenty_strategies_have_triggers(self):
        self.assertEqual(len(triggers.TRIGGERS), 20)
        for index in range(1, 21):
            strategy_id = "STRAT-{0:02d}".format(index)
            spec = triggers.trigger_for(strategy_id)
            self.assertIsNotNone(spec, strategy_id)
            self.assertTrue(spec.names, strategy_id)
            self.assertTrue(spec.conditions, strategy_id)
        self.assertIsNone(triggers.trigger_for("STRAT-99"))

    def test_bullish_momentum(self):
        self.assertTrue(triggers.TRIGGERS["STRAT-01"].triggered(view()))
        self.assertFalse(triggers.TRIGGERS["STRAT-01"].triggered(
            view(supertrend_up=False)))

    def test_bearish_momentum(self):
        bearish = view(close_micro_usdt=98_500_000, ema9=D("99_000_000"),
                       ema20=D("100_000_000"), supertrend_up=False,
                       rsi14=D("30"))
        self.assertTrue(triggers.TRIGGERS["STRAT-02"].triggered(bearish))

    def test_debit_spread_trend(self):
        self.assertTrue(triggers.TRIGGERS["STRAT-03"].triggered(
            view(macd_hist=D("1"))))
        self.assertFalse(triggers.TRIGGERS["STRAT-03"].triggered(
            view(macd_hist=D("-1"))))

    def test_range_condor(self):
        quiet = view(adx=D("10"), bbw_rank=D("10"), atr_pct=D("20"),
                     day_high_micro_usdt=100_600_000,
                     day_low_micro_usdt=100_000_000)
        self.assertTrue(triggers.TRIGGERS["STRAT-07"].triggered(quiet))
        self.assertFalse(triggers.TRIGGERS["STRAT-07"].triggered(
            view(adx=D("30"))))

    def test_vwap_pullback(self):
        at_vwap = view(close_micro_usdt=100_050_000,
                       vwap_micro_usdt=100_000_000, rsi14=D("50"),
                       ema20=D("99_000_000"))
        self.assertTrue(triggers.TRIGGERS["STRAT-12"].triggered(at_vwap))

    def test_directional_scalps(self):
        scalp = view(nearest_expiry_hours=12, volume=D("3_000_000"),
                     swing_high_micro_usdt=100_400_000)
        self.assertTrue(triggers.TRIGGERS["STRAT-15"].triggered(scalp))
        self.assertEqual(triggers.TRIGGERS["STRAT-15"].direction_for(scalp),
                         "CALL")
        bearish = replace(scalp, supertrend_up=False,
                          close_micro_usdt=99_000_000,
                          ema9=D("100_000_000"),
                          swing_low_micro_usdt=99_500_000)
        self.assertEqual(triggers.TRIGGERS["STRAT-15"].direction_for(bearish),
                         "PUT")
        self.assertFalse(triggers.TRIGGERS["STRAT-15"].triggered(
            replace(scalp, nearest_expiry_hours=48)))

    def test_breakout_direction(self):
        breakout = view(bbw_rank=D("10"), close_micro_usdt=102_000_000,
                        bb_upper=D("101_000_000"),
                        bb_lower=D("99_000_000"),
                        kc_upper=D("103_000_000"),
                        kc_lower=D("97_000_000"))
        self.assertTrue(triggers.TRIGGERS["STRAT-16"].triggered(breakout))
        self.assertEqual(triggers.TRIGGERS["STRAT-16"].direction_for(breakout),
                         "CALL")
        downside = replace(breakout, close_micro_usdt=98_000_000,
                           ema20=D("100_000_000"))
        self.assertEqual(triggers.TRIGGERS["STRAT-16"].direction_for(downside),
                         "PUT")

    def test_reversion_direction(self):
        oversold = view(day_low_micro_usdt=98_000_000,
                        bb_lower=D("99_000_000"), rsi14=D("20"))
        self.assertTrue(triggers.TRIGGERS["STRAT-19"].triggered(oversold))
        self.assertEqual(
            triggers.TRIGGERS["STRAT-19"].direction_for(oversold), "CALL")
        overbought = replace(oversold, day_low_micro_usdt=99_500_000,
                             day_high_micro_usdt=102_000_000,
                             bb_upper=D("101_000_000"), rsi14=D("80"))
        self.assertEqual(
            triggers.TRIGGERS["STRAT-19"].direction_for(overbought), "PUT")

    def test_epoch_open_scalp(self):
        opened = view(minutes_from_epoch_open=10, volume=D("4_000_000"))
        self.assertTrue(triggers.TRIGGERS["STRAT-20"].triggered(opened))
        self.assertEqual(triggers.TRIGGERS["STRAT-20"].direction_for(opened),
                         "CALL")
        self.assertFalse(triggers.TRIGGERS["STRAT-20"].triggered(
            replace(opened, minutes_from_epoch_open=120)))

    def test_missing_indicator_is_not_a_trigger(self):
        self.assertFalse(triggers.TRIGGERS["STRAT-01"].triggered(
            view(rsi14=None)))
        self.assertFalse(triggers.TRIGGERS["STRAT-10"].triggered(
            view(rv_pct=None)))


if __name__ == "__main__":
    unittest.main()
