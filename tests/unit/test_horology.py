"""Unit tests for continuous-session horology and dynamic time-stops."""
from __future__ import annotations

import datetime as dt
import unittest

from app.domain import strategies
from app.engine import horology

UTC = dt.timezone.utc


def at(hour=0, minute=0, second=0, day=1):
    return dt.datetime(2026, 1, day, hour, minute, second, tzinfo=UTC)


class TimeStopTests(unittest.TestCase):
    def test_every_frozen_strategy_uses_its_registered_max_hold(self):
        opened = at()
        expiry = opened + dt.timedelta(days=10)
        for spec in strategies.STRATEGIES:
            before = opened + dt.timedelta(
                minutes=spec.max_hold_minutes) - dt.timedelta(seconds=1)
            hit = opened + dt.timedelta(minutes=spec.max_hold_minutes)
            with self.subTest(strategy=spec.strategy_id):
                check = horology.evaluate_position_horology(
                    spec.strategy_id, opened, expiry, before)
                self.assertFalse(check.should_close)
                self.assertIsNone(check.exit_reason)
                check = horology.evaluate_position_horology(
                    spec.strategy_id, opened, expiry, hit)
                self.assertTrue(check.should_close)
                self.assertEqual(check.exit_reason, "TIME_STOP_EXCEEDED")
                self.assertEqual(check.time_remaining_seconds, 0)

    def test_remaining_seconds_before_time_stop(self):
        opened = at()
        expiry = opened + dt.timedelta(days=10)
        check = horology.evaluate_position_horology(
            "STRAT-01", opened, expiry,
            opened + dt.timedelta(hours=3, minutes=59, seconds=59))
        self.assertFalse(check.should_close)
        self.assertEqual(check.time_remaining_seconds, 1)

    def test_frozen_family_source_not_roadmap_list(self):
        self.assertEqual(strategies.get_strategy("STRAT-15").family, "SCALP")
        self.assertEqual(strategies.get_strategy("STRAT-19").family,
                         "RANGE_THETA")
        self.assertEqual(strategies.get_strategy("STRAT-13").family,
                         "MOMENTUM")
        self.assertEqual(strategies.get_strategy("STRAT-14").family,
                         "CALENDAR")


class ExpiryTests(unittest.TestCase):
    def test_exact_fifteen_minute_buffer(self):
        opened = at(0, 0)
        expiry = at(1, 0)
        before = horology.evaluate_position_horology(
            "STRAT-01", opened, expiry, at(0, 44, 59))
        self.assertFalse(before.should_close)
        self.assertEqual(before.minutes_to_settlement, 15)
        self.assertEqual(before.time_remaining_seconds, 1)
        at_buffer = horology.evaluate_position_horology(
            "STRAT-01", opened, expiry, at(0, 45))
        self.assertTrue(at_buffer.should_close)
        self.assertEqual(at_buffer.exit_reason, "EXPIRY_PROXIMITY_EXIT")
        self.assertEqual(at_buffer.minutes_to_settlement, 15)

    def test_exact_expiry_closes(self):
        check = horology.evaluate_position_horology(
            "STRAT-01", at(), at(1, 0), at(1, 0))
        self.assertTrue(check.should_close)
        self.assertEqual(check.exit_reason, "EXPIRY_PROXIMITY_EXIT")
        self.assertEqual(check.minutes_to_settlement, 0)

    def test_time_stop_wins_when_sooner_than_expiry_buffer(self):
        opened = at()
        expiry = opened + dt.timedelta(hours=8)
        check = horology.evaluate_position_horology(
            "STRAT-01", opened, expiry, opened + dt.timedelta(hours=4))
        self.assertTrue(check.should_close)
        self.assertEqual(check.exit_reason, "TIME_STOP_EXCEEDED")


class CalendarTests(unittest.TestCase):
    def test_front_leg_governs_calendar_exit(self):
        opened = at()
        front = at(1, 0)
        back = opened + dt.timedelta(hours=72)
        before = horology.evaluate_calendar_position_horology(
            "STRAT-14", opened, front, back, at(0, 44, 59))
        self.assertFalse(before.should_close)
        hit = horology.evaluate_calendar_position_horology(
            "STRAT-14", opened, front, back, at(0, 45))
        self.assertTrue(hit.should_close)
        self.assertEqual(hit.exit_reason, "EXPIRY_PROXIMITY_EXIT")

    def test_back_leg_must_be_after_front_leg(self):
        check = horology.evaluate_calendar_position_horology(
            "STRAT-14", at(), at(2, 0), at(2, 0), at(1, 0))
        self.assertTrue(check.should_close)
        self.assertEqual(check.exit_reason, horology.INVALID_TIME)

    def test_non_calendar_rejected_by_calendar_helper(self):
        with self.assertRaises(horology.HorologyError):
            horology.evaluate_calendar_position_horology(
                "STRAT-01", at(), at(1, 0), at(2, 0), at(0, 30))


class FailClosedTests(unittest.TestCase):
    def test_invalid_time_sequences_fail_closed(self):
        for opened, current, expiry in (
            (at(1, 0), at(0, 0), at(2, 0)),   # opened after current
            (at(), at(3, 0), at(2, 0)),       # current after expiry
            (at(2, 0), at(2, 0), at(1, 0)),   # opened after expiry
        ):
            check = horology.evaluate_position_horology(
                "STRAT-01", opened, expiry, current)
            self.assertTrue(check.should_close)
            self.assertEqual(check.exit_reason, horology.INVALID_TIME)
            self.assertEqual(check.time_remaining_seconds, 0)
            self.assertEqual(check.minutes_to_settlement, 0)

    def test_naive_datetimes_are_treated_as_utc(self):
        opened = dt.datetime(2026, 1, 1, 0, 0)
        expiry = dt.datetime(2026, 1, 2, 0, 0)
        current = dt.datetime(2026, 1, 1, 4, 0)
        check = horology.evaluate_position_horology(
            "STRAT-01", opened, expiry, current)
        self.assertTrue(check.should_close)
        self.assertEqual(check.exit_reason, "TIME_STOP_EXCEEDED")

    def test_unknown_strategy_and_bad_type_raise(self):
        with self.assertRaises(horology.HorologyError):
            horology.evaluate_position_horology("STRAT-99", at(), at(1, 0), at())
        with self.assertRaises(horology.HorologyError):
            horology.evaluate_position_horology("STRAT-01", 1, at(1, 0), at())


if __name__ == "__main__":
    unittest.main()
