"""Unit tests for venue discovery, the capability matrix and eligibility."""
from __future__ import annotations

import datetime as dt
import json
import pathlib
import unittest
from decimal import Decimal

from app.adapters import delta_client as dc
from app.domain import universe, venue

ROOT = pathlib.Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "tests" / "fixtures" / "venue_capabilities_2026-11-20.json"


def specs():
    raw = json.loads(FIXTURE.read_text(encoding="utf-8"))
    return [dc.normalize_instrument(item) for item in raw["products"]]


FIXTURE_NOW = dt.datetime(2026, 11, 20, 12, 0, tzinfo=dt.timezone.utc)


class CapabilityMatrixTests(unittest.TestCase):
    def test_matrix_reports_verified_classes_without_inventing_pairs(self):
        matrix = venue.capability_matrix(specs(), now=FIXTURE_NOW)
        rows = {(row["instrument_class"], row["underlying"]): row
                for row in matrix["rows"]}
        self.assertTrue(rows[("OPTION", "BTC")]["available"])
        self.assertTrue(rows[("OPTION", "ETH")]["available"])
        self.assertFalse(rows[("OPTION", "SOL")]["available"])
        self.assertTrue(rows[("PERP", "SOL")]["available"])
        self.assertTrue(rows[("SPOT", "BTC")]["available"])
        self.assertEqual(rows[("OPTION", "BTC")]["status"], venue.IMPLEMENTED)
        self.assertEqual(rows[("OPTION", "SOL")]["status"], venue.NOT_AVAILABLE)

    def test_cross_pairs_are_reported_as_not_listed(self):
        matrix = venue.capability_matrix(specs(), now=FIXTURE_NOW)
        self.assertEqual(matrix["cross_pairs"]["BTCETH"]["status"],
                         venue.NOT_AVAILABLE)
        self.assertEqual(matrix["cross_pairs"]["USDTINR"]["status"],
                         venue.NOT_AVAILABLE)
        self.assertIn("No USDT/INR pair", matrix["cross_pairs"]["USDTINR"]["reason"])

    def test_spot_quote_currency_is_inr(self):
        matrix = venue.capability_matrix(specs(), now=FIXTURE_NOW)
        self.assertEqual(matrix["spot_quote_currencies"], ["INR"])

    def test_register_is_exact_and_rejects_prefixes(self):
        self.assertEqual(universe.normalize_underlying("BTC"), "BTC")
        self.assertIsNone(universe.normalize_underlying("ETHFIUSD"))
        self.assertEqual(universe.perpetual_symbol("sol"), "SOLUSD")
        self.assertEqual(universe.spot_symbol("XRP"), "XRP_INR")
        self.assertIsNone(universe.spot_symbol("DOGE"))

    def test_instrument_view_rejects_unsupported_or_expired(self):
        spec = next(item for item in specs()
                    if item.symbol == "C-BTC-60000-211126")
        row = {
            "instrument_symbol": spec.symbol, "underlying": spec.underlying,
            "instrument_type": spec.instrument_type,
            "settlement_currency": spec.settlement_currency,
            "quote_currency": spec.quote_currency,
            "tick_size_micro_usdt": spec.tick_size_micro_usdt,
            "strike_price_micro_usdt": spec.strike_price_micro_usdt,
            "lot_size": spec.lot_size,
            "contract_multiplier": int(spec.contract_multiplier * 100_000_000),
            "expiry_at": spec.expiry_at,
        }
        view = venue.instrument_view(row)
        self.assertEqual(view.instrument_class, "OPTION")
        broken = dict(row, instrument_type="FORWARD")
        with self.assertRaises(venue.VenueError):
            venue.instrument_view(broken)
        expired = dict(row, expiry_at="2020-01-01T00:00:00.000Z")
        with self.assertRaises(venue.VenueError):
            venue.instrument_view(
                expired, now=dt.datetime(2026, 11, 20, tzinfo=dt.timezone.utc))

    def test_spot_view_requires_no_strike_or_expiry(self):
        spec = next(item for item in specs() if item.symbol == "BTC_INR")
        row = {
            "instrument_symbol": spec.symbol, "underlying": spec.underlying,
            "instrument_type": spec.instrument_type,
            "settlement_currency": "USDT", "quote_currency": "INR",
            "tick_size_micro_usdt": spec.tick_size_micro_usdt,
            "strike_price_micro_usdt": None, "lot_size": 1,
            "contract_multiplier": 100_000_000, "expiry_at": None,
        }
        view = venue.instrument_view(row)
        self.assertEqual(view.instrument_class, "SPOT")
        self.assertTrue(view.is_cash_instrument)


if __name__ == "__main__":
    unittest.main()
