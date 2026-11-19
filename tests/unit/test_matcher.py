"""Unit tests for the depth-aware synthetic paper matcher."""
from __future__ import annotations

import pathlib
import tempfile
import unittest

from app import db
from app.engine import matcher as mt


def leg(side="BUY", ask=10_000, bid=9_900, mark=1_000_000,
        multiplier_e8=100_000, depth=1_000_000_000, quantity=1_000,
        strike=100_000, symbol=None):
    return mt.OrderLeg(
        instrument_symbol=symbol or ("C-BTC-100000-261120" if side == "BUY"
                                     else "C-BTC-101000-261120"),
        underlying="BTC",
        option_type="CALL",
        side=side,
        quantity=quantity,
        contract_multiplier_e8=multiplier_e8,
        strike_price_micro_usdt=strike,
        lot_size=1,
        best_bid_micro_usdt=bid,
        best_ask_micro_usdt=ask,
        mark_price_micro_usdt=mark,
        depth_notional_micro_usdt=depth,
    )


def parent(*legs):
    return mt.ParentOrder(
        parent_trade_id="parent-1", strategy_id="STRAT-03",
        regime_id="REG-01", settlement_currency="USDT", legs=tuple(legs))


class SlippageTests(unittest.TestCase):
    def test_floor_and_half_spread(self):
        config = mt.MatcherConfig(impact_bps_e8=0)
        value = mt.slippage_atomic(leg(ask=10_000, bid=9_900), config)
        self.assertEqual(value, 1_000)  # ceil(0.001 * 1,000,000)

    def test_depth_impact_can_dominate(self):
        config = mt.MatcherConfig(impact_bps_e8=10_000_000)
        value = mt.slippage_atomic(
            leg(ask=10_000, bid=10_000, mark=1, depth=1, quantity=100_000),
            config)
        self.assertEqual(value, 100_000)

    def test_crossed_book_rejected(self):
        with self.assertRaises(mt.MatcherError):
            leg(ask=100, bid=200).validate()


class FillTests(unittest.TestCase):
    def setUp(self):
        self._raw = tempfile.TemporaryDirectory()
        self.conn = db.initialise(pathlib.Path(self._raw.name) / "sandwich.db")

    def tearDown(self):
        self.conn.close()
        self._raw.cleanup()

    def test_two_leg_parent_writes_orders_positions_and_tds(self):
        config = mt.MatcherConfig(impact_bps_e8=0)
        result = mt.execute_parent(
            self.conn,
            parent(leg("BUY"), leg("SELL", symbol="C-BTC-101000-261120",
                                   ask=5_100, bid=5_000)),
            config)
        self.assertEqual(len(result.fills), 2)
        self.assertEqual(result.fills[0].slippage_micro_usdt, 1_000)
        self.assertEqual(result.fills[0].fill_price_micro_usdt, 11_000)
        self.assertEqual(result.fills[1].fill_price_micro_usdt, 4_000)
        self.assertEqual(result.tds_reserve_micro_usdt,
                         result.fills[1].premium_micro_usdt // 100)
        orders = self.conn.execute(
            "SELECT status, side FROM orders ORDER BY order_id").fetchall()
        self.assertEqual([tuple(row) for row in orders],
                         [("FILLED", "BUY"), ("FILLED", "SELL")])
        positions = self.conn.execute(
            "SELECT status, contract_multiplier, btc_quantity_satoshi"
            " FROM positions ORDER BY id").fetchall()
        self.assertEqual(positions[0][0], "OPEN")
        self.assertEqual(positions[0][1], 100_000)
        self.assertEqual(positions[0][2], 100_000_000)
        tax = self.conn.execute(
            "SELECT amount_micro_usdt, rate_e8 FROM tax_reserve_entries").fetchone()
        self.assertEqual(tuple(tax), (result.tds_reserve_micro_usdt, 1_000_000))

    def test_debit_only_parent_has_no_tds_reserve(self):
        config = mt.MatcherConfig(impact_bps_e8=0)
        result = mt.execute_parent(
            self.conn,
            parent(leg("BUY", symbol="C-BTC-100000-261120"),
                   leg("BUY", symbol="C-BTC-101000-261120", ask=5_100,
                       bid=5_000)),
            config)
        self.assertEqual(result.tds_reserve_micro_usdt, 0)
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM tax_reserve_entries").fetchone()[0], 0)

    def test_duplicate_parent_is_atomic_and_rejected(self):
        config = mt.MatcherConfig(impact_bps_e8=0)
        mt.execute_parent(self.conn, parent(leg("BUY")), config)
        before = tuple(self.conn.execute(
            "SELECT COUNT(*) FROM orders").fetchone())
        with self.assertRaises(mt.MatcherError):
            mt.execute_parent(self.conn, parent(leg("BUY")), config)
        self.assertEqual(tuple(self.conn.execute(
            "SELECT COUNT(*) FROM orders").fetchone()), before)
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM positions").fetchone()[0], 1)

    def test_invalid_depth_and_crossed_book_do_not_write(self):
        for bad in (leg(depth=0), leg(ask=100, bid=200)):
            with self.subTest(bad=bad):
                with self.assertRaises(mt.MatcherError):
                    mt.execute_parent(self.conn, parent(bad))
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM orders").fetchone()[0], 0)

    def test_sell_cannot_go_non_positive(self):
        config = mt.MatcherConfig(impact_bps_e8=0)
        with self.assertRaises(mt.MatcherError):
            mt.execute_parent(self.conn, parent(leg("SELL", bid=500)), config)
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM orders").fetchone()[0], 0)

    def test_instrument_multiplier_is_exact_in_metadata(self):
        mt.execute_parent(self.conn, parent(leg("BUY")),
                          mt.MatcherConfig(impact_bps_e8=0))
        row = self.conn.execute(
            "SELECT metadata_json FROM positions").fetchone()[0]
        self.assertIn('"contract_multiplier": "0.001"', row)
        self.assertIn('"contract_multiplier_e8": 100000', row)


if __name__ == "__main__":
    unittest.main()
