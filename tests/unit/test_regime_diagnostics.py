"""INSUFFICIENT_DATA must say what is missing and what to do next."""
from __future__ import annotations

import unittest
from decimal import Decimal

from app.domain import regimes as rg
from tests.unit.test_regimes import features, make_bars

D = Decimal


class InsufficientDiagnosticTests(unittest.TestCase):
    def test_empty_ring_names_the_missing_input(self):
        result = rg.evaluate_regime([])
        self.assertIsNone(result.regime_id)
        self.assertEqual(result.gate_matched, "G0")
        self.assertEqual(result.diagnostic.code, "NO_BARS")
        self.assertEqual(result.diagnostic.missing, ("closed_5m_bars",))
        self.assertIn("wait", result.diagnostic.action.lower())

    def test_warmup_reports_progress_and_estimate(self):
        result = rg.evaluate_regime(make_bars("flat", 100))
        self.assertEqual(result.diagnostic.code, "WARMUP")
        self.assertIn("100/160", result.diagnostic.detail)
        self.assertIn("60 more", result.diagnostic.detail)
        self.assertIn("5h", result.diagnostic.detail)
        self.assertEqual(result.diagnostic.missing, ("warmup_bars",))

    def test_feed_latency_is_named_in_seconds(self):
        result = rg.evaluate_regime(make_bars("flat", 200),
                                    feed_latency_ms=6200.0)
        self.assertEqual(result.diagnostic.code, "FEED_STALLED")
        self.assertIn("6.2s", result.diagnostic.detail)
        self.assertIn("5.0s", result.diagnostic.detail)

    def test_unknown_latency_fails_closed_with_a_reason(self):
        result = rg.evaluate_regime(make_bars("flat", 200),
                                    feed_latency_ms=None)
        self.assertEqual(result.diagnostic.code, "FEED_STALLED")
        self.assertIn("unknown", result.diagnostic.detail)

    def test_duplicate_bars_are_counted(self):
        bars = make_bars("flat", 200)
        bars.append(bars[-1])
        result = rg.evaluate_regime(bars)
        self.assertEqual(result.diagnostic.code, "DUPLICATE_BARS")
        self.assertIn("1 duplicate", result.diagnostic.detail)

    def test_malformed_bars_are_counted(self):
        bars = make_bars("flat", 200)
        bars[-1] = rg.Bar(
            candle_open_at=bars[-1].candle_open_at, open=D(100),
            high=D(99), low=D(98), close=D(100), volume=D(1))
        result = rg.evaluate_regime(bars)
        self.assertEqual(result.diagnostic.code, "INVALID_BARS")
        self.assertIn("1 of 200", result.diagnostic.detail)

    def test_classified_regime_is_labelled(self):
        result = rg.evaluate_regime(make_bars("flat", 220))
        self.assertIsNotNone(result.regime_id)
        self.assertEqual(result.diagnostic.code, rg.CLASSIFIED)
        self.assertEqual(result.diagnostic.action, "")


class NoMatchDiagnosticTests(unittest.TestCase):
    def test_transition_band_explains_the_deliberate_gap(self):
        diagnostic = rg.no_match_diagnostic(features(
            adx=D(18), atr_percentile=D(52), flat_ma=True))
        self.assertEqual(diagnostic.code, "NO_MATCH")
        self.assertIn("35–65", diagnostic.detail)
        self.assertIn("intentionally unclassified", diagnostic.action)

    def test_dead_zone_is_named(self):
        diagnostic = rg.no_match_diagnostic(features(adx=D("22.4")))
        self.assertIn("20–25", diagnostic.detail)
        self.assertIn("22.4", diagnostic.detail)
        self.assertEqual(diagnostic.missing, ("trend_strength",))

    def test_trend_without_direction_lists_unmet_conditions(self):
        diagnostic = rg.no_match_diagnostic(features(
            adx=D(30), plus_di=D(10), minus_di=D(9), ema_slope=D(0)))
        self.assertIn("ADX 30.0", diagnostic.detail)
        self.assertIn("directional spread", diagnostic.detail)
        self.assertIn("EMA20 slope", diagnostic.detail)
        self.assertIn("close sits exactly on EMA20", diagnostic.detail)
        self.assertEqual(len(diagnostic.missing), 3)

    def test_range_without_flat_averages(self):
        diagnostic = rg.no_match_diagnostic(features(
            adx=D(18), atr_percentile=D(20), flat_ma=False))
        self.assertEqual(diagnostic.missing, ("flat_moving_averages",))
        self.assertIn("not flat", diagnostic.detail)

    def test_diagnostic_serialises_for_telemetry(self):
        payload = rg.no_match_diagnostic(
            features(adx=D(18), atr_percentile=D(52))).as_dict()
        self.assertEqual(payload["code"], "NO_MATCH")
        self.assertIsInstance(payload["missing"], list)
        self.assertTrue(payload["detail"])
        self.assertTrue(payload["action"])


if __name__ == "__main__":
    unittest.main()
