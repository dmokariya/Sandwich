"""Integration tests for POST /api/power/state on an ephemeral loopback port."""
from __future__ import annotations

import json
import pathlib
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

from app import db, state, web
from app.config import Settings

ROOT = pathlib.Path(__file__).resolve().parents[2]
INDEX = (ROOT / "app" / "templates" / "index.html").read_bytes()


def power_payload(target, source="POWERSTATION",
                  timestamp="2026-11-19T12:15:00Z"):
    return {"target_state": target, "source": source,
            "timestamp_utc": timestamp}


class PowerWebhookTests(unittest.TestCase):
    def setUp(self) -> None:
        self._raw = tempfile.TemporaryDirectory()
        self.tmp = pathlib.Path(self._raw.name)
        self.settings = Settings(
            host="127.0.0.1", port=6262,
            db_path=self.tmp / "sandwich.db",
            manifest_path=ROOT / "protected.manifest.json",
            static_dir=ROOT / "app" / "static",
            backup_dir=self.tmp / "backups", environment={})
        self.conn = db.initialise(self.settings.db_path)
        self.ctx = web.Context(self.conn, self.settings, {"ok": True})
        self.server = ThreadingHTTPServer(
            ("127.0.0.1", 0), web._handler_for(self.ctx, INDEX))
        self.server.daemon_threads = True
        self.thread = threading.Thread(
            target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.server.server_address[1]
        self._opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}))

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.ctx.resources.teardown()
        state.mark_shutdown(self.conn, clean=True)
        self.conn.close()
        self.thread.join(5)
        self._raw.cleanup()

    def post(self, payload, raw=None):
        body = raw if raw is not None else json.dumps(payload).encode("utf-8")
        request = urllib.request.Request(
            "http://127.0.0.1:{0}/api/power/state".format(self.port),
            data=body, headers={"Content-Type": "application/json"},
            method="POST")
        try:
            with self._opener.open(request, timeout=5) as response:
                return response.status, json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))

    def test_valid_power_on_then_power_off_tears_down_resources(self):
        torn_down = []
        self.ctx.register_resource("feed", lambda: torn_down.append(True))

        status, body = self.post(power_payload("POWER_ON"))
        self.assertEqual(status, 200)
        self.assertEqual(body["status"], "ACCEPTED")
        self.assertEqual(body["current_state"], "AUTOTRADER_RUNNING")
        self.assertIs(state.load(self.conn), state.Power.AUTOTRADER_RUNNING)

        status, body = self.post(power_payload("POWER_OFF"))
        self.assertEqual(status, 200)
        self.assertEqual(body["status"], "ACCEPTED")
        self.assertEqual(body["current_state"], "POWER_OFF")
        self.assertTrue(body["resources_torn_down"])
        self.assertEqual(torn_down, [True])
        self.assertIs(state.load(self.conn), state.Power.POWER_OFF)

        audit = self.conn.execute(
            "SELECT details FROM constitutional_audit_log"
            " WHERE check_name='power_gate' ORDER BY id DESC LIMIT 1"
        ).fetchone()[0]
        self.assertIn("AUTOTRADER_RUNNING->POWER_OFF", audit)
        self.assertIn("source=POWERSTATION", audit)
        self.assertIn("timestamp_utc=2026-11-19T12:15:00.000Z", audit)

    def test_power_off_with_active_position_returns_409_and_preserves_state(self):
        status, _ = self.post(power_payload("POWER_ON"))
        self.assertEqual(status, 200)
        self.conn.execute(
            "INSERT INTO positions (reference, status, quantity)"
            " VALUES ('POWER-BLOCK','OPEN',1)")
        torn_down = []
        self.ctx.register_resource("feed", lambda: torn_down.append(True))

        status, body = self.post(power_payload("POWER_OFF"))
        self.assertEqual(status, 409)
        self.assertEqual(body, {
            "status": "REJECTED",
            "current_state": "AUTOTRADER_RUNNING",
            "error": ("INVARIANT_VIOLATION: Cannot enter POWER_OFF with "
                      "active positions."),
        })
        self.assertIs(state.load(self.conn), state.Power.AUTOTRADER_RUNNING)
        self.assertEqual(torn_down, [])

    def test_malformed_and_unauthorised_payloads_return_400(self):
        cases = [
            power_payload("POWER_ON", source="DASHBOARD"),
            power_payload("AUTOTRADER_RUNNING"),
            power_payload("BOGUS"),
            power_payload("POWER_ON", timestamp="2026-11-19T12:15:00+05:30"),
            power_payload("POWER_ON", timestamp=None),
        ]
        for payload in cases:
            with self.subTest(payload=payload):
                status, body = self.post(payload)
                self.assertEqual(status, 400)
                self.assertEqual(body["status"], "REJECTED")
                self.assertEqual(body["error"], "BAD_REQUEST")
        status, body = self.post({}, raw=b"{not-json")
        self.assertEqual(status, 400)
        self.assertEqual(body["status"], "REJECTED")

    def test_idempotent_target_is_accepted_without_duplicate_state_change(self):
        status, first = self.post(power_payload("POWER_ON"))
        self.assertEqual(status, 200)
        status, second = self.post(power_payload("POWER_ON"))
        self.assertEqual(status, 200)
        self.assertEqual(first["current_state"], second["current_state"])
        self.assertEqual(first["current_state"], "AUTOTRADER_RUNNING")
        self.assertIs(state.load(self.conn), state.Power.AUTOTRADER_RUNNING)


if __name__ == "__main__":
    unittest.main()
