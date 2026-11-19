"""Live HTTP smoke test on the fixed port 6262.

Skipped when another process already owns 6262, so the test never disturbs a
running instance.
"""
from __future__ import annotations

import json
import pathlib
import socket
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

from app import state, web
from app.config import Settings
from app.main import create_app

ROOT = pathlib.Path(__file__).resolve().parents[2]
BASE = "http://127.0.0.1:6262"


def settings_for(tmp: pathlib.Path) -> Settings:
    return Settings(
        host="127.0.0.1",
        port=6262,
        db_path=tmp / "sandwich.db",
        manifest_path=ROOT / "protected.manifest.json",
        static_dir=ROOT / "app" / "static",
        backup_dir=tmp / "backups",
        environment={},
    )


def get(path: str):
    with urllib.request.urlopen(BASE + path, timeout=5) as response:
        return response.status, json.loads(response.read().decode("utf-8"))


def post(target: str):
    data = json.dumps({"target": target}).encode("utf-8")
    request = urllib.request.Request(
        BASE + "/api/state", data=data,
        headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


class Port6262Tests(unittest.TestCase):
    def setUp(self) -> None:
        self._raw = tempfile.TemporaryDirectory()
        self.tmp = pathlib.Path(self._raw.name)
        self.settings = settings_for(self.tmp)

    def tearDown(self) -> None:
        self._raw.cleanup()

    def test_busy_port_is_a_hard_failure(self) -> None:
        probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            try:
                probe.bind(("127.0.0.1", 6262))
                probe.listen(1)
            except OSError:
                self.skipTest("6262 is already owned; busy-port test skipped")
            with self.assertRaises(web.PortInUseError):
                web.build_server(self.settings, None)
        finally:
            probe.close()

    def test_http_round_trip_and_state_guard(self) -> None:
        if web.port_is_busy(self.settings):
            self.skipTest("6262 is already owned by a running instance")

        ctx = create_app(self.settings)
        server = web.build_server(self.settings, ctx)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            status, health = get("/api/health")
            self.assertEqual(status, 200)
            self.assertTrue(health["ok"])
            self.assertEqual(health["app"], "Sandwich")
            self.assertEqual(health["port"], 6262)
            self.assertEqual(health["state"]["app_power_state"], "POWER_OFF")

            self.assertEqual(post("POWER_ON")[0], 200)
            self.assertEqual(post("AUTOTRADER_RUNNING")[0], 200)
            self.assertEqual(post("TAKE_BREAK")[0], 200)
            self.assertEqual(post("POWER_ON")[0], 200)
            status, body = post("POWER_OFF")
            self.assertEqual(status, 200)
            self.assertEqual(body["state"]["app_power_state"], "POWER_OFF")

            self.assertEqual(post("POWER_ON")[0], 200)
            ctx.conn.execute(
                "INSERT INTO positions (reference, status, quantity)"
                " VALUES ('P-LIVE', 'OPEN', 1)")
            status, body = post("POWER_OFF")
            self.assertEqual(status, 409)
            self.assertEqual(body["error"], "transition_refused")

            status, snap = get("/api/snapshot")
            self.assertEqual(status, 200)
            self.assertEqual(snap["state"]["app_power_state"], "POWER_ON")
            self.assertEqual(snap["counts"]["positions_active"], 1)
            self.assertFalse(snap["state"]["workers_allowed"])
            self.assertEqual(snap["pragmas"]["journal_mode"], "wal")
        finally:
            server.shutdown()
            server.server_close()
            state.mark_shutdown(ctx.conn, clean=True)
            ctx.conn.close()
            thread.join(5)


if __name__ == "__main__":
    unittest.main()
