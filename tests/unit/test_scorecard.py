"""Unit tests for the atomic constitutional scorecard.

Classification is the post-cost R-multiple under the owner amendment:
WIN at R >= +0.35, SCRATCH in [-0.10, +0.35), LOSS below -0.10.
"""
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
        self.path = pathlib.Path(self._raw.name) / "sandwich.db"
        self.conn = db.initialise(self.path)

    def tearDown(self) -> None:
        self.conn.close()
        self._raw.cleanup()

    def bucket(self, strategy="STRAT-01", regime="REG-01"):
        return self.conn.execute(
            "SELECT experience_score, wins_counter, losses_counter,"
            " total_promotions, total_demotions"
            " FROM strategy_regime_matrix"
            " WHERE strategy_id=? AND regime_id=?",
            (strategy, regime)).fetchone()

    def record(self, trade_id, net=500_000, risk=1_000_000):
        return sc.record_trade(
            self.conn, trade_id, "STRAT-01", "REG-01", net, risk)

    def test_r_multiple_boundaries_are_economic(self):
        self.assertIs(sc.classify_outcome(350_000, 1_000_000)[0], sc.Outcome.WIN)
        self.assertIs(sc.classify_outcome(349_999, 1_000_000)[0], sc.Outcome.SCRATCH)
        self.assertIs(sc.classify_outcome(-100_000, 1_000_000)[0], sc.Outcome.SCRATCH)
        self.assertIs(sc.classify_outcome(-100_001, 1_000_000)[0], sc.Outcome.LOSS)
        self.assertIs(sc.classify_outcome(0, 1_000_000)[0], sc.Outcome.SCRATCH)
        self.assertIs(sc.classify_outcome(1, 1_000_000)[0], sc.Outcome.SCRATCH)
        self.assertIs(sc.classify_outcome(-1, 1_000_000)[0], sc.Outcome.SCRATCH)

    def test_large_positive_net_with_negative_r_is_a_scratch(self):
        # Economic threshold: a large loss can still be a scratch when R_plan
        # is much larger. This is the owner's stated reason for R-banding.
        self.assertIs(sc.classify_outcome(100_000, 10_000_000)[0],
                      sc.Outcome.SCRATCH)

    def test_missing_or_unusable_r_fails_closed(self):
        for risk in (None, 0, -1, 1.5, True):
            with self.subTest(risk=risk):
                with self.assertRaises(sc.ScorecardError):
                    sc.record_trade(
                        self.conn, "r-{0}".format(risk), "STRAT-01",
                        "REG-01", 25_000, risk)

    def test_r_multiple_is_reported(self):
        result = self.record("diag", 250_000, 1_000_000)
        self.assertEqual(result.r_multiple, D("0.25"))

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

    def test_negative_score_never_eliminates_a_strategy(self):
        for index in range(100):
            self.record("loss-{0}".format(index), -500_000)
        score, _wins, _losses, _promotions, demotions = self.bucket()
        self.assertEqual(score, -50)
        self.assertEqual(demotions, 10)
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM strategy_regime_matrix").fetchone()[0], 120)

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
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM score_events").fetchone()[0], 0)

    def test_float_or_boolean_net_is_rejected(self):
        for net in (1.5, True):
            with self.subTest(net=net):
                with self.assertRaises(sc.ScorecardError):
                    sc.record_trade(
                        self.conn, "bad", "STRAT-01", "REG-01", net, 1)

    def test_buckets_are_fully_independent(self):
        self.record("one")
        self.assertEqual(tuple(self.bucket("STRAT-01", "REG-01")),
                         (0, 1, 0, 0, 0))
        self.assertEqual(tuple(self.bucket("STRAT-01", "REG-02")),
                         (0, 0, 0, 0, 0))
        self.assertEqual(tuple(self.bucket("STRAT-02", "REG-01")),
                         (0, 0, 0, 0, 0))

    def test_counters_survive_reopen(self):
        for index in range(3):
            self.record("persist-{0}".format(index))
        self.conn.close()
        self.conn = db.initialise(self.path)
        self.assertEqual(tuple(self.bucket()), (0, 3, 0, 0, 0))
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM score_events").fetchone()[0], 3)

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

    def test_score_events_store_the_classifying_r(self):
        self.record("r-stored", 350_000, 1_000_000)
        stored = self.conn.execute(
            "SELECT r_multiple_x10000 FROM score_events"
            " WHERE trade_id='r-stored'").fetchone()[0]
        self.assertEqual(stored, 3500)

    def test_score_events_are_append_only(self):
        self.record("append")
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute("UPDATE score_events SET outcome='LOSS'")
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute("DELETE FROM score_events")


if __name__ == "__main__":
    unittest.main()
