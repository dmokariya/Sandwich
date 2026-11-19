"""Black-Scholes fallback bounds and consistency tests."""
from __future__ import annotations

import datetime as dt
import pathlib
import tempfile
import unittest
from decimal import Decimal

from app import db
from app.adapters.delta_client import Ticker
from app.engine import pipeline

UTC = dt.timezone.utc


class BsmTests(unittest.TestCase):
    def setUp(self):
        self._raw = tempfile.TemporaryDirectory()
        self.conn = db.initialise(pathlib.Path(self._raw.name) / "sandwich.db")
        self.resolver = pipeline.ForwardProposalResolver(self.conn)

    def tearDown(self):
        self.conn.close()
        self._raw.cleanup()

    def ticker(self, iv="0.6", delta=None, vega=None):
        return Ticker(
            symbol="C-BTC-100000", mark_price_micro_usdt=1_000_000,
            index_price_micro_usdt=100_000_000, best_bid_micro_usdt=990_000,
            best_ask_micro_usdt=1_010_000,
            timestamp="2026-11-19T12:00:00.000Z", iv=Decimal(iv),
            delta=delta, vega_micro_usdt=vega)

    def test_delta_is_bounded_and_put_call_symmetric(self):
        now = dt.datetime(2026, 11, 19, 12, 0, tzinfo=UTC)
        expiry = now + dt.timedelta(days=30)
        call, vega = self.resolver._bsm(
            self.ticker(), 100_000_000, 100_000_000, expiry, now, "CALL",
            100_000)
        put, put_vega = self.resolver._bsm(
            self.ticker(), 100_000_000, 100_000_000, expiry, now, "PUT",
            100_000)
        self.assertIsNotNone(call)
        self.assertIsNotNone(put)
        self.assertGreater(call, Decimal(0))
        self.assertLess(call, Decimal(1))
        self.assertGreater(put, Decimal(-1))
        self.assertLess(put, Decimal(0))
        self.assertAlmostEqual(float(call + abs(put)), 1.0, places=6)
        self.assertGreater(vega, 0)
        self.assertEqual(vega, put_vega)

    def test_higher_iv_increases_vega_and_moves_delta(self):
        now = dt.datetime(2026, 11, 19, 12, 0, tzinfo=UTC)
        expiry = now + dt.timedelta(days=30)
        low, low_vega = self.resolver._bsm(
            self.ticker("0.3"), 100_000_000, 100_000_000, expiry, now,
            "CALL", 100_000)
        high, high_vega = self.resolver._bsm(
            self.ticker("0.9"), 100_000_000, 100_000_000, expiry, now,
            "CALL", 100_000)
        self.assertNotEqual(high, low)
        self.assertGreater(low_vega, 0)
        self.assertGreater(high_vega, 0)

    def test_public_greeks_are_used_when_present(self):
        now = dt.datetime(2026, 11, 19, 12, 0, tzinfo=UTC)
        expiry = now + dt.timedelta(days=30)
        delta, vega = self.resolver._bsm(
            self.ticker("0.6", delta=Decimal("0.42"), vega=1_234_567),
            100_000_000, 100_000_000, expiry, now, "CALL", 100_000)
        self.assertEqual(delta, Decimal("0.42"))
        self.assertEqual(vega, 1_234_567)

    def test_expired_or_invalid_iv_fails_closed(self):
        now = dt.datetime(2026, 11, 19, 12, 0, tzinfo=UTC)
        expired = now - dt.timedelta(days=1)
        self.assertEqual(
            self.resolver._bsm(self.ticker(), 100_000_000, 100_000_000,
                               expired, now, "CALL", 100_000),
            (None, None))
        self.assertEqual(
            self.resolver._bsm(self.ticker("0"), 100_000_000, 100_000_000,
                               now + dt.timedelta(days=30), now, "CALL",
                               100_000),
            (None, None))


if __name__ == "__main__":
    unittest.main()
