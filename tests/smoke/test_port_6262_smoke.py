"""Live port 6262 ownership and PowerGate invariants."""
from __future__ import annotations

import json
import socket
import unittest
import urllib.request


BASE = "http://127.0.0.1:6262"


def _get(path: str):
    with urllib.request.build_opener(
            urllib.request.ProxyHandler({})).open(BASE + path, timeout=8) as response:
        return response.status, json.loads(response.read().decode("utf-8"))


class Port6262SmokeTests(unittest.TestCase):
    def test_port_6262_is_bound_and_refuses_a_second_listener(self):
        probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            probe.settimeout(2)
            self.assertEqual(probe.connect_ex(("127.0.0.1", 6262)), 0)
        finally:
            probe.close()

        second = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        second.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            with self.assertRaises(OSError):
                second.bind(("127.0.0.1", 6262))
        finally:
            second.close()

    def test_live_autotrader_is_on_with_workers(self):
        status, snapshot = _get("/api/snapshot")
        self.assertEqual(status, 200)
        self.assertEqual(snapshot["state"]["app_power_state"],
                         "AUTOTRADER_RUNNING")
        self.assertTrue(snapshot["state"]["workers_allowed"])
        self.assertGreaterEqual(snapshot["state"]["workers"], 1)
        self.assertGreaterEqual(snapshot["counts"]["positions_active"], 0)
        self.assertEqual(snapshot["counts"]["buckets"], 120)
        self.assertEqual(snapshot["pragmas"]["journal_mode"], "wal")
        self.assertEqual(snapshot["port"], 6262)


if __name__ == "__main__":
    unittest.main()
