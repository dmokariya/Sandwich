"""Unit tests for the depth-aware synthetic paper matcher."""
from __future__ import annotations

import pathlib
import sqlite3
import tempfile
import unittest

from app import db
from app.engine import bootstrap, matcher as mt


def book(ask=10_000, bid=9_900, size=1_000_000,
         symbol="C-BTC-100000-261120"):
    return mt.OrderBook(
        symbol,
        bids=(mt.BookLevel(bid, size),),
        asks=(mt.BookLevel(ask, size),),
    )


def leg(side="BUY", ask=10_000, bid=9_900, size=1_000_000,
        quantity=1_000, mark=100_000_000, ltp=1_000_000,
        multiplier_e8=100_000, symbol=None):
    symbol = symbol or ("C-BTC-100000-261120" if side == "BUY"
                        else "C-BTC-101000-261120")
    return mt.OrderLeg(
        instrument_symbol=symbol,
        underlying="BTC",
        option_type="CALL",
        side=side,
        quantity=quantity,
        contract_multiplier_e8=multiplier_e8,
        strike_price_micro_usdt=100_000,
        lot_size=1,
        book=book(ask, bid, size, symbol),
        ltp_micro_usdt=ltp,
        underlying_mark_micro_usdt=mark,
    )


def parent(*legs):
    return mt.ParentOrder(
        parent_trade_id="parent-1", strategy_id="STRAT-03",
        regime_id="REG-01", settlement_currency="USDT", legs=tuple(legs),
        r_plan_micro_usdt=20_000)


class SlippageTests(unittest.TestCase):
    def test_half_spread_dominates(self):
        cfg = mt.MatcherConfig(floor_bps_e8=0, illiquidity_step_bps_e8=0)
        value = mt.calculate_slippage(
            book(ask=10_000, bid=9_900, size=10),
            mt.OrderSide.BUY, 1, 1, cfg)
        self.assertEqual(value, 50)

    def test_floor_dominates(self):
        cfg = mt.MatcherConfig(illiquidity_step_bps_e8=0)
        value = mt.calculate_slippage(
            book(), mt.OrderSide.BUY, 1, 1_000_000, cfg)
        self.assertEqual(value, 2_000)

    def test_depth_impact_dominates(self):
        cfg = mt.MatcherConfig(floor_bps_e8=0, illiquidity_step_bps_e8=0)
        depth_book = mt.OrderBook(
            "C-BTC-100000-261120",
            bids=(mt.BookLevel(9_990, 10),),
            asks=(mt.BookLevel(10_000, 1), mt.BookLevel(11_000, 1)),
        )
        value = mt.calculate_slippage(
            depth_book, mt.OrderSide.BUY, 2, 1, cfg)
        self.assertEqual(value, 500)

    def test_insufficient_depth_adds_illiquidity_step(self):
        cfg = mt.MatcherConfig(floor_bps_e8=0, illiquidity_step_bps_e8=200_000)
        depth_book = mt.OrderBook(
            "C-BTC-100000-261120",
            bids=(mt.BookLevel(9_990, 10),),
            asks=(mt.BookLevel(10_000, 1),),
        )
        value = mt.calculate_slippage(
            depth_book, mt.OrderSide.BUY, 2, 1, cfg)
        self.assertEqual(value, 10)

    def test_crossed_book_rejected(self):
        with self.assertRaises(mt.MatcherError):
            mt.OrderBook(
                "X", bids=(mt.BookLevel(200, 1),),
                asks=(mt.BookLevel(100, 1),)).validate()


class MatcherTests(unittest.TestCase):
    def setUp(self):
        self._raw = tempfile.TemporaryDirectory()
        self.conn = db.initialise(pathlib.Path(self._raw.name) / "sandwich.db")
        bootstrap.ensure_account(self.conn)

    def tearDown(self):
        self.conn.close()
        self._raw.cleanup()

    def test_execute_two_leg_parent_writes_orders_and_positions(self):
        cfg = mt.MatcherConfig(illiquidity_step_bps_e8=0)
        result = mt.execute_parent(
            self.conn,
            parent(leg("BUY"), leg("SELL", ask=5_100, bid=5_000)),
            cfg)
        self.assertEqual(len(result.fills), 2)
        self.assertEqual(result.fills[0].fill_price_micro_usdt, 12_000)
        self.assertEqual(result.fills[1].fill_price_micro_usdt, 3_000)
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
        risk = self.conn.execute(
            "SELECT margin_requirement_micro_usdt, r_contract_micro_usdt"
            " FROM trade_risk WHERE trade_id='parent-1'").fetchone()
        self.assertEqual(tuple(risk), (0, 0))

    def test_paper_balance_tracks_fees_and_settlement(self):
        from app.engine import bootstrap
        bootstrap.ensure_account(self.conn)
        request = mt.ParentOrder(
            parent_trade_id="parent-balance", strategy_id="STRAT-03",
            regime_id="REG-01", settlement_currency="USDT",
            legs=(leg("BUY"),), margin_required_micro_usdt=2_000_000,
            r_contract_micro_usdt=4_000_000, r_plan_micro_usdt=20_000)
        result = mt.execute_parent(
            self.conn, request,
            mt.MatcherConfig(illiquidity_step_bps_e8=0))
        after_entry = self.conn.execute(
            "SELECT balance_micro_usdt FROM account_balances"
            " WHERE account_id='PAPER_TRADING_MAIN'").fetchone()[0]
        self.assertEqual(
            after_entry, 10_000_000_000 - result.total_friction_micro_usdt)
        risk = self.conn.execute(
            "SELECT margin_requirement_micro_usdt, r_contract_micro_usdt"
            " FROM trade_risk WHERE trade_id='parent-balance'").fetchone()
        self.assertEqual(tuple(risk), (2_000_000, 4_000_000))

        reference = "parent-balance-P0"
        close = mt.settle_parent(
            self.conn, "parent-balance", {reference: 10_500})
        after_close = self.conn.execute(
            "SELECT balance_micro_usdt FROM account_balances"
            " WHERE account_id='PAPER_TRADING_MAIN'").fetchone()[0]
        self.assertEqual(
            after_close,
            after_entry + close.gross_settlement_micro_usdt
            - close.exit_friction_micro_usdt
            - close.tds_reserve_micro_usdt)
        self.assertEqual(
            close.net_realized_pnl_micro_usdt,
            close.gross_settlement_micro_usdt
            - close.entry_friction_micro_usdt
            - close.exit_friction_micro_usdt
            - close.tds_reserve_micro_usdt)

    def test_close_writes_one_score_event_from_net_pnl(self):
        from app.engine import bootstrap
        bootstrap.ensure_account(self.conn)
        request = mt.ParentOrder(
            parent_trade_id="parent-score", strategy_id="STRAT-03",
            regime_id="REG-01", settlement_currency="USDT",
            legs=(leg("BUY"),), margin_required_micro_usdt=2_000_000,
            r_contract_micro_usdt=4_000_000, r_plan_micro_usdt=20_000)
        mt.execute_parent(
            self.conn, request,
            mt.MatcherConfig(illiquidity_step_bps_e8=0))
        close = mt.settle_parent(
            self.conn, "parent-score", {"parent-score-P0": 50_000})
        self.assertEqual(close.outcome, "WIN")
        event = self.conn.execute(
            "SELECT outcome, net_pnl_micro_usdt FROM score_events"
            " WHERE trade_id='parent-score'").fetchone()
        self.assertEqual(tuple(event),
                         ("WIN", close.net_realized_pnl_micro_usdt))
        bucket = self.conn.execute(
            "SELECT wins_counter FROM strategy_regime_matrix"
            " WHERE strategy_id='STRAT-03' AND regime_id='REG-01'").fetchone()
        self.assertEqual(bucket[0], 1)
        with self.assertRaises(mt.MatcherError):
            mt.settle_parent(
                self.conn, "parent-score", {"parent-score-P0": 50_000})
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM score_events").fetchone()[0], 1)

    def test_costs_can_turn_positive_gross_into_a_loss(self):
        from app.engine import bootstrap
        bootstrap.ensure_account(self.conn)
        request = mt.ParentOrder(
            parent_trade_id="parent-cost", strategy_id="STRAT-03",
            regime_id="REG-01", settlement_currency="USDT",
            legs=(leg("BUY"),), margin_required_micro_usdt=2_000_000,
            r_contract_micro_usdt=4_000_000, r_plan_micro_usdt=20_000)
        mt.execute_parent(
            self.conn, request,
            mt.MatcherConfig(illiquidity_step_bps_e8=0))
        close = mt.settle_parent(
            self.conn, "parent-cost", {"parent-cost-P0": 12_001})
        self.assertGreaterEqual(close.gross_settlement_micro_usdt, 0)
        self.assertLess(close.net_realized_pnl_micro_usdt, 0)
        self.assertEqual(close.outcome, "LOSS")

    def test_fee_cap_and_gst(self):
        cfg = mt.MatcherConfig(floor_bps_e8=0, illiquidity_step_bps_e8=0)
        result = mt.execute_parent(
            self.conn,
            parent(leg("BUY", ask=100, bid=99, ltp=1_000)),
            cfg)
        # 0.03% of 100 USDT notional = 30,000, capped at 10% of 102,000 premium.
        self.assertEqual(result.fills[0].exchange_fee_micro_usdt, 11)
        self.assertEqual(result.gst_micro_usdt, 2)

    def test_entry_does_not_create_tds(self):
        mt.execute_parent(self.conn, parent(leg("BUY")),
                          mt.MatcherConfig(illiquidity_step_bps_e8=0))
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM tax_reserve_entries").fetchone()[0], 0)

    def test_close_positive_settlement_reserves_tds(self):
        cfg = mt.MatcherConfig(illiquidity_step_bps_e8=0)
        mt.execute_parent(
            self.conn,
            parent(leg("BUY"), leg("SELL", ask=5_100, bid=5_000)),
            cfg)
        result = mt.settle_parent(
            self.conn, "parent-1",
            {"parent-1-P0": 20_000, "parent-1-P1": 5_000}, cfg)
        self.assertGreater(result.gross_settlement_micro_usdt, 0)
        self.assertGreater(result.tds_reserve_micro_usdt, 0)
        self.assertEqual(result.closed_positions, 2)
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM positions WHERE status='OPEN'").fetchone()[0], 0)
        tax = self.conn.execute(
            "SELECT amount_micro_usdt, rate_e8 FROM tax_reserve_entries").fetchone()
        self.assertEqual(tuple(tax), (result.tds_reserve_micro_usdt, 1_000_000))
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute("UPDATE tax_reserve_entries SET amount_micro_usdt=0")

    def test_duplicate_parent_rolls_back(self):
        cfg = mt.MatcherConfig(illiquidity_step_bps_e8=0)
        mt.execute_parent(self.conn, parent(leg("BUY")), cfg)
        before = tuple(self.conn.execute(
            "SELECT COUNT(*) FROM orders").fetchone())
        with self.assertRaises(mt.MatcherError):
            mt.execute_parent(self.conn, parent(leg("BUY")), cfg)
        self.assertEqual(tuple(self.conn.execute(
            "SELECT COUNT(*) FROM orders").fetchone()), before)
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM positions").fetchone()[0], 1)

    def test_unseeded_account_fails_closed(self):
        self.conn.execute("DELETE FROM account_balances")
        with self.assertRaises(mt.MatcherError):
            mt.execute_parent(self.conn, parent(leg("BUY")),
                              mt.MatcherConfig(illiquidity_step_bps_e8=0))
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM orders").fetchone()[0], 0)

    def test_invalid_quantity_and_depth_do_not_write(self):
        with self.assertRaises(mt.MatcherError):
            mt.execute_parent(self.conn, parent(leg(quantity=0)))
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM orders").fetchone()[0], 0)

    def test_multiplier_is_exact_in_metadata(self):
        mt.execute_parent(self.conn, parent(leg("BUY")),
                          mt.MatcherConfig(illiquidity_step_bps_e8=0))
        row = self.conn.execute(
            "SELECT metadata_json FROM positions").fetchone()[0]
        self.assertIn('"contract_multiplier": "0.001"', row)
        self.assertIn('"contract_multiplier_e8": 100000', row)


if __name__ == "__main__":
    unittest.main()
