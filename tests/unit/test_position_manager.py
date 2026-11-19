"""Automatic exit-management tests (stop, target, trail, time, expiry)."""
from __future__ import annotations

import datetime as dt
import json
import pathlib
import tempfile
import unittest
from decimal import Decimal

from app import db
from app.adapters.delta_client import Ticker
from app.engine import bootstrap, direct, matcher, position_manager

UTC = dt.timezone.utc
MICRO = 1_000_000


def quote_book(symbol, bid, ask):
    return matcher.OrderBook(
        symbol, bids=(matcher.BookLevel(bid, 1000),),
        asks=(matcher.BookLevel(ask, 1000),))


def option_ticker(symbol, mark, index=100 * MICRO):
    return Ticker(
        symbol=symbol, mark_price_micro_usdt=mark,
        index_price_micro_usdt=index, best_bid_micro_usdt=mark,
        best_ask_micro_usdt=mark, timestamp="2026-11-20T12:00:00.000Z",
        delta=Decimal("0.5"), vega_micro_usdt=1_000_000)


class PositionManagerTests(unittest.TestCase):
    def setUp(self):
        self._raw = tempfile.TemporaryDirectory()
        self.path = pathlib.Path(self._raw.name) / "sandwich.db"
        self.conn = db.initialise(self.path)
        bootstrap.ensure_account(self.conn)

    def tearDown(self):
        self.conn.close()
        self._raw.cleanup()

    def seed_option(self, trade_id="opt-1", strategy="STRAT-01",
                    entry=10 * MICRO, opened_hours=1,
                    expiry=None, meta=None):
        expiry = expiry or (
            dt.datetime.now(UTC) + dt.timedelta(days=2)).strftime(
                "%Y-%m-%dT%H:%M:%S.000Z")
        opened = (dt.datetime.now(UTC) - dt.timedelta(hours=opened_hours)
                  ).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        metadata = {
            "strategy_id": strategy, "regime_id": "REG-01",
            "expiry_at": expiry, "side": "BUY", "option_type": "CALL",
            "contract_multiplier_e8": 100_000,
            "underlying_mark_micro_usdt": 100 * MICRO,
            "entry_gst_micro_usdt": 0, "r_plan_micro_usdt": 2_000,
        }
        metadata.update(meta or {})
        self.conn.execute(
            "INSERT INTO positions (reference, trade_id, instrument_symbol,"
            " underlying, instrument_type, settlement_currency,"
            " strike_price_micro_usdt, contract_multiplier, lot_size,"
            " status, quantity, entry_price_micro_usdt, premium_micro_usdt,"
            " fees_micro_usdt, funding_micro_usdt, metadata_json, opened_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            ("{0}-P0".format(trade_id), trade_id, "C-BTC-100000-261126",
             "BTC", "CALL", "USDT", 100 * MICRO, 100_000, 1, "OPEN", 1,
             entry, entry, 100, 0, json.dumps(metadata), opened))
        self.conn.execute(
            "INSERT INTO trade_risk (trade_id, margin_requirement_micro_usdt,"
            " r_contract_micro_usdt) VALUES (?,?,?)",
            (trade_id, 10_000, 10_000))

    def manage(self, bid, mark, now=None, risk_off=False, strategy="STRAT-01"):
        symbol = "C-BTC-100000-261126"
        return position_manager.manage_open_positions(
            self.conn, {symbol: option_ticker(symbol, mark)},
            {symbol: quote_book(symbol, bid, bid + MICRO)},
            matcher.MatcherConfig(illiquidity_step_bps_e8=0),
            direct.DirectConfig(),
            now=now or dt.datetime.now(UTC),
            underlying_marks={"BTC": 100 * MICRO}, risk_off=risk_off)

    def test_profit_target_closes_and_scores_once(self):
        self.seed_option()
        closed = self.manage(14 * MICRO, 14 * MICRO)
        self.assertEqual(len(closed), 1)
        self.assertEqual(closed[0].reason, position_manager.TARGET)
        self.assertEqual(self.conn.execute(
            "SELECT status FROM positions WHERE trade_id='opt-1'").fetchone()[0],
            "CLOSED")
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM score_events WHERE trade_id='opt-1'"
        ).fetchone()[0], 1)
        self.assertEqual(self.manage(14 * MICRO, 14 * MICRO), [])

    def test_stop_loss_closes(self):
        self.seed_option()
        closed = self.manage(7 * MICRO, 7 * MICRO)
        self.assertEqual(len(closed), 1)
        self.assertEqual(closed[0].reason, position_manager.STOP)
        self.assertEqual(closed[0].outcome, "LOSS")

    def test_time_stop_closes_without_a_new_candle(self):
        self.seed_option(opened_hours=6)  # MOMENTUM cap is 4 hours
        closed = self.manage(10 * MICRO, 10 * MICRO)
        self.assertEqual(len(closed), 1)
        self.assertEqual(closed[0].reason, position_manager.TIME_STOP)

    def test_trailing_stop_closes_after_a_retrace(self):
        self.seed_option(strategy="STRAT-02", meta={
            "trailing_high_micro_usdt": 20 * MICRO})
        closed = self.manage(13 * MICRO, 13 * MICRO)
        self.assertEqual(len(closed), 1)
        self.assertEqual(closed[0].reason, position_manager.TRAIL)

    def test_expired_contract_settles_at_intrinsic_and_cannot_stay_open(self):
        expired = (dt.datetime.now(UTC) - dt.timedelta(minutes=1)).strftime(
            "%Y-%m-%dT%H:%M:%S.000Z")
        self.seed_option(expiry=expired)
        closed = self.manage(1, 1)
        self.assertEqual(len(closed), 1)
        self.assertEqual(closed[0].reason, position_manager.EXPIRY)
        self.assertEqual(self.conn.execute(
            "SELECT status FROM positions WHERE trade_id='opt-1'").fetchone()[0],
            "CLOSED")

    def test_risk_off_forces_exit(self):
        self.seed_option()
        closed = self.manage(10 * MICRO, 10 * MICRO, risk_off=True)
        self.assertEqual(len(closed), 1)
        self.assertEqual(closed[0].reason, position_manager.RISK_OFF)

    def test_restart_preserves_position_and_then_manages_it(self):
        self.seed_option()
        self.conn.close()
        self.conn = db.initialise(self.path)
        closed = self.manage(14 * MICRO, 14 * MICRO)
        self.assertEqual(len(closed), 1)
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM score_events").fetchone()[0], 1)

    def test_missing_quote_fails_closed_without_closing(self):
        self.seed_option()
        closed = position_manager.manage_open_positions(
            self.conn, {}, {}, matcher.MatcherConfig(), direct.DirectConfig(),
            now=dt.datetime.now(UTC))
        self.assertEqual(closed, [])
        self.assertEqual(self.conn.execute(
            "SELECT status FROM positions WHERE trade_id='opt-1'").fetchone()[0],
            "OPEN")


if __name__ == "__main__":
    unittest.main()

    def test_expired_contract_settles_without_a_live_book(self):
        expired = (dt.datetime.now(UTC) - dt.timedelta(minutes=1)).strftime(
            "%Y-%m-%dT%H:%M:%S.000Z")
        self.seed_option(expiry=expired)
        closed = position_manager.manage_open_positions(
            self.conn, {}, {}, matcher.MatcherConfig(), direct.DirectConfig(),
            now=dt.datetime.now(UTC),
            underlying_marks={"BTC": 100 * MICRO})
        self.assertEqual(len(closed), 1)
        self.assertEqual(closed[0].reason, position_manager.EXPIRY)
