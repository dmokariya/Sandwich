"""Atomic price conversion and round-trip cost gate."""
from __future__ import annotations

import unittest

from app.engine import direct, matcher, pipeline


class PriceDistanceTests(unittest.TestCase):
    def test_multiplier_scale_not_micro_scale(self):
        # A 1 USDT loss on 0.001 BTC is a 1,000 USDT per-BTC move.
        self.assertEqual(pipeline._price_distance(1_000_000, 100_000),
                         1_000_000_000)
        # A 0.30% loss on 72.857224 USDT notional is a 0.30% price move.
        self.assertEqual(pipeline._price_distance(218_572, 100_000_000),
                         218_572)

    def test_zero_units_fails_closed(self):
        with self.assertRaises(pipeline.PipelineError):
            pipeline._price_distance(1, 0)


class DirectFrictionTests(unittest.TestCase):
    def test_perp_round_trip_includes_fees_gst_and_exit_slippage(self):
        notional = 100_000_000  # 100 USDT in micro-USDT
        # 0.05% each way = 50,000 + 50,000; GST 18,000; exit floor 20 bps
        # = 200,000.
        self.assertEqual(
            direct.estimate_round_trip_friction(notional, "PERP", "BUY"),
            318_000)

    def test_spot_buy_has_zero_entry_fee_but_pays_the_exit_fee(self):
        notional = 100_000_000
        # Entry commission 0; exit 0.10% = 100,000; GST 18,000; exit floor
        # 200,000.
        self.assertEqual(
            direct.estimate_round_trip_friction(notional, "SPOT", "BUY"),
            318_000)


class OptionFrictionTests(unittest.TestCase):
    def _leg(self, premium: int) -> matcher.OrderLeg:
        symbol = "C-BTC-100000-261231"
        return matcher.OrderLeg(
            instrument_symbol=symbol, underlying="BTC", option_type="CALL",
            side="BUY", quantity=1, contract_multiplier_e8=100_000,
            strike_price_micro_usdt=100_000_000, lot_size=1,
            book=matcher.OrderBook(
                symbol,
                bids=(matcher.BookLevel(premium - 100, 1_000),),
                asks=(matcher.BookLevel(premium, 1_000),)),
            ltp_micro_usdt=premium, underlying_mark_micro_usdt=100_000_000)

    def test_cheap_premium_cannot_cover_round_trip_cost(self):
        cheap = matcher.estimate_round_trip_friction([self._leg(10_000)])
        self.assertGreater(cheap, 2)  # a 2-micro target is doomed

    def test_realistic_premium_clears_the_cost_gate(self):
        cost = matcher.estimate_round_trip_friction([self._leg(1_000_000)])
        # 0.03% of 100,000 micro underlying notional = 30 micro each way,
        # 18% GST, plus 0.20% of the 1 USDT premium exit slippage.
        self.assertEqual(cost, 74)


if __name__ == "__main__":
    unittest.main()
