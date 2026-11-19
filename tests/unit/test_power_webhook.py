"""Unit tests for PowerStation payload validation and resource teardown."""
from __future__ import annotations

import unittest

from app import state, web


def payload(**overrides):
    data = {
        "target_state": "POWER_ON",
        "source": "POWERSTATION",
        "timestamp_utc": "2026-11-19T12:15:00Z",
    }
    data.update(overrides)
    return data


class PowerPayloadTests(unittest.TestCase):
    def test_valid_power_on_payload(self):
        target, timestamp = web.validate_power_request(payload())
        self.assertIs(target, state.Power.POWER_ON)
        self.assertEqual(timestamp, "2026-11-19T12:15:00.000Z")

    def test_power_off_payload(self):
        target, _ = web.validate_power_request(
            payload(target_state="POWER_OFF"))
        self.assertIs(target, state.Power.POWER_OFF)

    def test_wrong_source_is_rejected(self):
        with self.assertRaises(web.PowerRequestError):
            web.validate_power_request(payload(source="DASHBOARD"))

    def test_non_power_target_is_rejected(self):
        for target in ("AUTOTRADER_RUNNING", "TAKE_BREAK", "BOGUS", 1):
            with self.subTest(target=target):
                with self.assertRaises(web.PowerRequestError):
                    web.validate_power_request(payload(target_state=target))

    def test_missing_and_non_utc_timestamps_are_rejected(self):
        for value in (None, "", "not-a-time", "2026-11-19T12:15:00+05:30",
                      "2026-11-19T12:15:00"):
            with self.subTest(value=value):
                with self.assertRaises(web.PowerRequestError):
                    web.validate_power_request(payload(timestamp_utc=value))

    def test_fractional_utc_is_normalized(self):
        _, timestamp = web.validate_power_request(
            payload(timestamp_utc="2026-11-19T12:15:00.123456Z"))
        self.assertEqual(timestamp, "2026-11-19T12:15:00.123Z")

    def test_loopback_addresses(self):
        self.assertTrue(web.is_loopback_address("127.0.0.1"))
        self.assertTrue(web.is_loopback_address("::1"))
        self.assertFalse(web.is_loopback_address("8.8.8.8"))
        self.assertFalse(web.is_loopback_address("not-an-ip"))


class ResourceRegistryTests(unittest.TestCase):
    def test_teardown_calls_every_resource_once_and_clears(self):
        calls = []
        registry = web.ResourceRegistry()
        registry.register("feed", lambda: calls.append("feed"))
        registry.register("poll", lambda: calls.append("poll"))
        self.assertEqual(registry.teardown(), [])
        self.assertEqual(calls, ["feed", "poll"])
        self.assertEqual(len(registry), 0)
        self.assertEqual(registry.teardown(), [])

    def test_teardown_reports_failure_and_continues(self):
        calls = []
        registry = web.ResourceRegistry()
        registry.register("bad", lambda: (_ for _ in ()).throw(RuntimeError("x")))
        registry.register("good", lambda: calls.append("good"))
        self.assertEqual(registry.teardown(), ["bad"])
        self.assertEqual(calls, ["good"])
        self.assertEqual(len(registry), 0)


if __name__ == "__main__":
    unittest.main()
