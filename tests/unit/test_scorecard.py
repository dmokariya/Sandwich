"""Unit tests for the atomic constitutional scorecard."""
from __future__ import annotations

import pathlib
import sqlite3
import tempfile
import unittest
from decimal import Decimal

from app import db
from app.engine import scorecard as sc

D = Decimal


class ScorecardTests(unittest.TestCase):
    def setUp(self) -> None:
        self._raw = tempfile.TemporaryDirectory()
        self.conn = db.initialise(pathlib.Path(self._raw.name) / "sandwich.db")

    def tearDown(self) -> None:
        self.conn.close()
        self._raw.cleanup()

    def bucket(self):
        return self.conn.execute(
            "SELECT experience_score, wins_counter, losses_counter,"
            " total_promotions, total_demotions"
            " FROM strategy_regime_matrix"
            " WHERE strategy_id='STRAT-01' AND regime_id='REG-01'").fetchone()

    def record(self, trade_id, net=500_000, risk=1_000_000):
        return sc.record_trade(
            self.conn, trade_id, "STRAT-01", "REG-01", net, risk)

    def test_r_multiple_boundaries(self):
        self.assertIs(sc.classify_outcome(350_000, 1_000_000)[0], sc.Outcome.WIN)
        self.assertIs(sc.classify_outcome(349_999, 1_000_000)[0], sc.Outcome.SCRATCH)
        self.assertIs(sc.classify_outcome(-100_000, 1_000_000)[0], sc.Outcome.SCRATCH)
        self.assertIs(sc.classify_outcome(-100_001, 1_000_000)[0], sc.Outcome.LOSS)
        self.assertIs(sc.classify_outcome(0, 1_000_000)[0], sc.Outcome.SCRATCH)

    def test_ten_wins_promote_ten_points(self):
        for index in range(10):
            result = self.record("win-{0}".format(index))
        self.assertIs(result.outcome, sc.Outcome.WIN)
        self.assertEqual(result.score_delta, 10)
        self.assertEqual(result.wins_counter, 0)
        self.assertEqual(result.losses_counter, 0)
        self.assertEqual(result.experience_score, 10)
        self.assertEqual(result.total_promotions, 1)
        self.assertEqual(tuple(self.bucket()), (10, 0, 0, 1, 0))

    def test_ten_losses_demote_five_points(self):
        for index in range(10):
            result = self.record("loss-{0}".format(index), -500_000)
        self.assertIs(result.outcome, sc.Outcome.LOSS)
        self.assertEqual(result.score_delta, -5)
        self.assertEqual(result.losses_counter, 0)
        self.assertEqual(result.wins_counter, 0)
        self.assertEqual(result.experience_score, -5)
        self.assertEqual(result.total_demotions, 1)
        self.assertEqual(tuple(self.bucket()), (-5, 0, 0, 0, 1))

    def test_scratch_never_moves_counters_or_score(self):
        for index in range(9):
            self.record("win-{0}".format(index))
        result = self.record("scratch", 0)
        self.assertIs(result.outcome, sc.Outcome.SCRATCH)
        self.assertEqual(result.wins_counter, 9)
        self.assertEqual(result.losses_counter, 0)
        self.assertEqual(result.experience_score, 0)
        result = self.record("win-9")
        self.assertEqual(result.wins_counter, 0)
        self.assertEqual(result.experience_score, 10)

    def test_rounding_does_not_change_classification(self):
        result = self.record("near-win", 349_999)
        self.assertIs(result.outcome, sc.Outcome.SCRATCH)
        row = self.conn.execute(
            "SELECT outcome, r_multiple_x10000 FROM score_events"
            " WHERE trade_id='near-win'").fetchone()
        self.assertEqual(tuple(row), ("SCRATCH", 3500))

    def test_duplicate_trade_id_rolls_back_bucket_and_event(self):
        self.record("dup")
        before = tuple(self.bucket())
        with self.assertRaises(sc.ScorecardError):
            self.record("dup", -500_000)
        self.assertEqual(tuple(self.bucket()), before)
        count = self.conn.execute(
            "SELECT COUNT(*) FROM score_events WHERE trade_id='dup'").fetchone()[0]
        self.assertEqual(count, 1)

    def test_unknown_bucket_rejected_without_event(self):
        with self.assertRaises(sc.ScorecardError):
            sc.record_trade(self.conn, "x", "STRAT-99", "REG-01", 1, 1)
        count = self.conn.execute(
            "SELECT COUNT(*) FROM score_events").fetchone()[0]
        self.assertEqual(count, 0)

    def test_invalid_risk_and_float_are_rejected(self):
        for risk in (0, -1, 1.5, True):
            with self.subTest(risk=risk):
                with self.assertRaises(sc.ScorecardError):
                    sc.record_trade(self.conn, "bad", "STRAT-01", "REG-01", 1, risk)
        with self.assertRaises(sc.ScorecardError):
            sc.record_trade(self.conn, "bad-float", "STRAT-01", "REG-01", 1.5, 1)

    def test_welford_mean_variance_and_lcb(self):
        diag = sc.welford_diagnostics([D(1), D(2), D(3)])
        self.assertEqual(diag.n, 3)
        self.assertEqual(diag.mean, D(2))
        self.assertEqual(diag.variance, D(1))
        self.assertEqual(diag.stddev, D(1))
        expected = D(2) - D("2.920") * D(1) / D(3).sqrt()
        self.assertEqual(diag.lcb_95, expected)

    def test_diagnostics_insufficient_and_large_sample(self):
        one = sc.welford_diagnostics([D(1)])
        self.assertEqual(one.n, 1)
        self.assertIsNone(one.variance)
        self.assertIsNone(one.lcb_95)
        large = sc.welford_diagnostics([D(1)] * 31)
        self.assertEqual(large.t_value, D("1.645"))
        self.assertEqual(large.lcb_95, D(1))

    def test_bucket_diagnostics_include_new_trade(self):
        result = self.record("diag")
        self.assertEqual(result.diagnostics.n, 1)
        self.assertEqual(result.diagnostics.mean, D("0.5"))
        self.assertIsNone(result.diagnostics.lcb_95)

    def test_score_events_are_append_only(self):
        self.record("append")
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute("UPDATE score_events SET outcome='LOSS'")
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute("DELETE FROM score_events")


if __name__ == "__main__":
    unittest.main()
