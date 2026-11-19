"""End-to-end acceptance tests for atomicity, fees, restart and paper-only."""
from __future__ import annotations

import datetime as dt
import pathlib
import tempfile
import unittest
from decimal import Decimal

from app import db
from app.adapters import delta_client
from app.engine import bootstrap, matcher, scorecard

UTC = dt.timezone.utc
MICRO = 1_000_000
SYMBOL = "C-BTC-100000-261231"
EXPIRY = "2026-12-31T08:00:00.000Z"


def book(symbol=SYMBOL, bid=9_900, ask=10_000):
    return matcher.OrderBook(
        symbol, bids=(matcher.BookLevel(bid, 1_000),),
        asks=(matcher.BookLevel(ask, 1_000),))


def parent(trade_id="t-1", legs=1):
    order_legs = []
    for index in range(legs):
        symbol = SYMBOL if index == 0 else "C-BTC-101000-261231"
        order_legs.append(matcher.OrderLeg(
            instrument_symbol=symbol, underlying="BTC", option_type="CALL",
            side="BUY", quantity=1, contract_multiplier_e8=100_000,
            strike_price_micro_usdt=100_000_000 + index * MICRO,
            lot_size=1, book=book(symbol),
            ltp_micro_usdt=1_000_000,
            underlying_mark_micro_usdt=100 * MICRO, expiry_at=EXPIRY))
    return matcher.ParentOrder(
        parent_trade_id=trade_id, strategy_id="STRAT-01",
        regime_id="REG-01", settlement_currency="USDT",
        legs=tuple(order_legs), margin_required_micro_usdt=1_000_000,
        r_contract_micro_usdt=1_000_000, r_plan_micro_usdt=500_000)


class AcceptanceTests(unittest.TestCase):
    def setUp(self):
        self._raw = tempfile.TemporaryDirectory()
        self.path = pathlib.Path(self._raw.name) / "sandwich.db"
        self.conn = db.initialise(self.path)
        bootstrap.ensure_account(self.conn)
        for symbol, strike in ((SYMBOL, 100_000_000),
                               ("C-BTC-101000-261231", 101_000_000)):
            self.conn.execute(
                "INSERT OR REPLACE INTO instruments (instrument_symbol,"
                " underlying, instrument_type, settlement_currency,"
                " quote_currency, tick_size_micro_usdt,"
                " strike_price_micro_usdt, lot_size, contract_multiplier,"
                " expiry_at, is_active) VALUES (?,?,?,?,?,?,?,?,?,?,1)",
                (symbol, "BTC", "CALL", "USDT", "USDT", 100_000, strike,
                 1, 100_000, EXPIRY))

    def tearDown(self):
        self.conn.close()
        self._raw.cleanup()

    def balance(self):
        return self.conn.execute(
            "SELECT balance_micro_usdt FROM account_balances"
            " WHERE account_id='PAPER_TRADING_MAIN' AND currency='USDT'"
        ).fetchone()[0]

    def test_multileg_parent_is_atomic_and_cannot_half_fill(self):
        broken = parent("atomic", legs=2)
        object.__setattr__(broken.legs[1], "book", matcher.OrderBook(
            "C-BTC-101000-261231", bids=(), asks=()))
        with self.assertRaises(matcher.MatcherError):
            matcher.execute_parent(self.conn, broken)
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM orders").fetchone()[0], 0)
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM positions").fetchone()[0], 0)

    def test_option_fees_are_counted_once_across_the_parent_lifecycle(self):
        start = self.balance()
        matcher.execute_parent(
            self.conn, parent("fees"),
            matcher.MatcherConfig(illiquidity_step_bps_e8=0))
        after_entry = self.balance()
        self.assertLess(after_entry, start)
        close = matcher.settle_parent(
            self.conn, "fees", {"fees-P0": 20_000},
            matcher.MatcherConfig(illiquidity_step_bps_e8=0),
            underlying_marks_micro_usdt={"BTC": 100 * MICRO},
            exit_reason="PROFIT_TARGET")
        final = self.balance()
        self.assertEqual(final, start + close.net_realized_pnl_micro_usdt)
        self.assertEqual(close.closed_positions, 1)
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM score_events WHERE trade_id='fees'"
        ).fetchone()[0], 1)
        self.assertEqual(self.conn.execute(
            "SELECT exit_reason FROM exit_events WHERE trade_id='fees'"
        ).fetchone()[0], "PROFIT_TARGET")

    def test_learning_is_idempotent(self):
        first = scorecard.record_trade(
            self.conn, "learn-1", "STRAT-01", "REG-01", 500_000, 1_000_000)
        before = self.conn.execute(
            "SELECT experience_score, wins_counter FROM strategy_regime_matrix"
            " WHERE strategy_id='STRAT-01' AND regime_id='REG-01'"
        ).fetchone()
        with self.assertRaises(scorecard.ScorecardError):
            scorecard.record_trade(
                self.conn, "learn-1", "STRAT-01", "REG-01",
                500_000, 1_000_000)
        after = self.conn.execute(
            "SELECT experience_score, wins_counter FROM strategy_regime_matrix"
            " WHERE strategy_id='STRAT-01' AND regime_id='REG-01'"
        ).fetchone()
        self.assertEqual(tuple(before), tuple(after))
        self.assertIs(first.outcome, scorecard.Outcome.WIN)

    def test_restart_preserves_orders_positions_and_score_history(self):
        matcher.execute_parent(
            self.conn, parent("restart"),
            matcher.MatcherConfig(illiquidity_step_bps_e8=0))
        matcher.settle_parent(
            self.conn, "restart", {"restart-P0": 20_000},
            matcher.MatcherConfig(illiquidity_step_bps_e8=0),
            underlying_marks_micro_usdt={"BTC": 100 * MICRO})
        counts = tuple(self.conn.execute(
            "SELECT (SELECT COUNT(*) FROM orders),"
            " (SELECT COUNT(*) FROM positions WHERE status='CLOSED'),"
            " (SELECT COUNT(*) FROM score_events),"
            " (SELECT COUNT(*) FROM exit_events)").fetchone())
        self.conn.close()
        self.conn = db.initialise(self.path)
        again = tuple(self.conn.execute(
            "SELECT (SELECT COUNT(*) FROM orders),"
            " (SELECT COUNT(*) FROM positions WHERE status='CLOSED'),"
            " (SELECT COUNT(*) FROM score_events),"
            " (SELECT COUNT(*) FROM exit_events)").fetchone())
        self.assertEqual(counts, again)
        self.assertEqual(counts[2], 1)

    def test_shallow_book_is_completed_with_a_penalty_not_a_partial_parent(self):
        order = parent("shallow")
        object.__setattr__(order.legs[0], "quantity", 5_000)
        result = matcher.execute_parent(
            self.conn, order,
            matcher.MatcherConfig(illiquidity_step_bps_e8=200_000))
        self.assertEqual(result.fills[0].leg.quantity, 5_000)
        row = self.conn.execute(
            "SELECT quantity, status FROM positions WHERE trade_id='shallow'"
        ).fetchone()
        self.assertEqual(tuple(row), (5_000, "OPEN"))
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM orders WHERE trade_id='shallow'"
        ).fetchone()[0], 1)

    def test_no_live_order_route_is_reachable(self):
        self.assertEqual(
            delta_client.assert_public_path("/v2/products"), "/v2/products")
        for path in delta_client.PUBLIC_PATHS:
            self.assertNotIn("order", path.replace("orderbook", ""))
        with self.assertRaises(delta_client.ReadOnlyViolation):
            delta_client.assert_public_path("/v2/" + "or" + "ders")
        # Every execution path writes the seeded paper account only.
        matcher.execute_parent(
            self.conn, parent("paper"),
            matcher.MatcherConfig(illiquidity_step_bps_e8=0))
        accounts = {row[0] for row in self.conn.execute(
            "SELECT account_id FROM account_balances")}
        self.assertEqual(accounts, {"PAPER_TRADING_MAIN"})


if __name__ == "__main__":
    unittest.main()
