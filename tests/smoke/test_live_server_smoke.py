"""Live read-only smoke tests against the running 6262 daemon.

These tests never bind 6262 and never mutate the PowerGate, so they are safe to
run while the production daemon is serving. A missing daemon is a failure, not
a skip: Step 5.4 requires the integrated service to be live.
"""
from __future__ import annotations

import json
import unittest
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:6262"


def _opener():
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def get(path: str):
    request = urllib.request.Request(BASE + path)
    with _opener().open(request, timeout=8) as response:
        return response, response.read()


class LiveServerSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        try:
            response, _ = get("/api/health")
        except (urllib.error.URLError, OSError) as exc:
            raise AssertionError(
                "Sandwich is not running on 6262: {0}".format(exc))
        if response.status != 200:
            raise AssertionError("Sandwich health is not 200")

    def test_root_dashboard_and_health(self):
        response, body = get("/")
        self.assertEqual(response.status, 200)
        self.assertEqual(response.headers["Content-Type"],
                         "text/html; charset=utf-8")
        self.assertIn(b'<link rel="stylesheet" href="/style.css">', body)
        self.assertIn(b'<script src="/app.js" defer></script>', body)
        self.assertNotIn(b"<script>", body)
        csp = response.headers["Content-Security-Policy"]
        self.assertIn("default-src 'self'", csp)
        self.assertIn("script-src 'self'", csp)
        self.assertNotIn("unsafe-inline", csp)

        response, body = get("/api/dashboard")
        self.assertEqual(response.status, 200)
        payload = json.loads(body.decode("utf-8"))
        self.assertEqual(payload["snapshot"]["state"]["app_power_state"],
                         "AUTOTRADER_RUNNING")
        self.assertTrue(payload["snapshot"]["state"]["workers_allowed"])
        self.assertGreaterEqual(payload["snapshot"]["state"]["workers"], 1)
        self.assertEqual(len(payload["buckets"]), 120)
        self.assertIn("chain", payload)

        response, body = get("/api/health")
        self.assertEqual(response.status, 200)
        health = json.loads(body.decode("utf-8"))
        self.assertTrue(health["ok"])
        self.assertEqual(health["app"], "Sandwich")
        self.assertEqual(health["port"], 6262)
        self.assertEqual(health["state"]["app_power_state"],
                         "AUTOTRADER_RUNNING")

    def test_telemetry_streams_and_cross_origin_is_refused(self):
        import http.client
        connection = http.client.HTTPConnection(
            "127.0.0.1", 6262, timeout=8)
        try:
            connection.request("GET", "/api/telemetry")
            response = connection.getresponse()
            self.assertEqual(response.status, 200)
            head = response.read1(4096).decode("utf-8")
        finally:
            connection.close()
        self.assertIn("event: dashboard", head)
        self.assertIn("AUTOTRADER_RUNNING", head)

        request = urllib.request.Request(
            BASE + "/api/state",
            data=json.dumps({"target": "POWER_ON"}).encode("utf-8"),
            headers={"Content-Type": "application/json",
                     "Origin": "https://example.invalid"},
            method="POST")
        try:
            with _opener().open(request, timeout=8) as response:
                self.fail("cross-origin control must be refused")
        except urllib.error.HTTPError as exc:
            self.assertEqual(exc.code, 403)
            self.assertIn(b"loopback", exc.read())
        _, body = get("/api/snapshot")
        self.assertEqual(
            json.loads(body.decode("utf-8"))["state"]["app_power_state"],
            "AUTOTRADER_RUNNING")


if __name__ == "__main__":
    unittest.main()
