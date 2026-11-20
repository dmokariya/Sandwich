"""Durable operational log: writes, redaction, tracebacks and filtering."""
from __future__ import annotations

import pathlib
import tempfile
import time
import unittest

from app import db, logbook
from app.redaction import Redactor


class LogBookTests(unittest.TestCase):
    def setUp(self) -> None:
        self._raw = tempfile.TemporaryDirectory()
        self.tmp = pathlib.Path(self._raw.name)
        self.conn = db.initialise(self.tmp / "sandwich.db")
        self.log_path = logbook.configure(
            self.tmp / "logs" / "sandwich.log", force=True, stream=False)
        self.book = logbook.LogBook(
            self.conn, redactor=Redactor(["super-secret-token"]))

    def tearDown(self) -> None:
        self.conn.close()
        self._raw.cleanup()

    def rows(self):
        return self.conn.execute(
            "SELECT level, subsystem, message, metadata_json"
            " FROM system_logs ORDER BY id").fetchall()

    def test_record_persists_level_subsystem_and_metadata(self) -> None:
        self.book.warning("feed", "ticker refresh failed",
                          {"symbol": "BTCUSD", "attempt": 2})
        row = self.rows()[-1]
        self.assertEqual(row[0], "WARNING")
        self.assertEqual(row[1], "feed")
        self.assertEqual(row[2], "ticker refresh failed")
        self.assertIn('"symbol": "BTCUSD"', row[3])
        self.assertTrue(self.log_path.exists())

    def test_exception_captures_type_message_and_traceback(self) -> None:
        try:
            raise RuntimeError("synthetic failure")
        except RuntimeError as exc:
            self.book.exception("sweep", "sweep step failed", exc,
                                {"step": "hydration"})
        row = self.rows()[-1]
        self.assertEqual(row[0], "ERROR")
        self.assertIn('"error_type": "RuntimeError"', row[3])
        self.assertIn("synthetic failure", row[3])
        self.assertIn("test_exception_captures_type_message_and_traceback",
                      row[3])

    def test_secrets_are_redacted_in_message_and_metadata(self) -> None:
        self.book.error(
            "venues", "client_secret=super-secret-token failed",
            {"token": "super-secret-token"})
        row = self.rows()[-1]
        self.assertNotIn("super-secret-token", row[2])
        self.assertNotIn("super-secret-token", row[3])
        self.assertIn("[REDACTED]", row[2])

    def test_invalid_level_is_recorded_as_error(self) -> None:
        self.book.record("NOISY", "app", "bad level")
        self.assertEqual(self.rows()[-1][0], "ERROR")

    def test_logging_never_raises_when_database_is_closed(self) -> None:
        self.conn.close()
        try:
            self.book.exception("boot", "database already closed")
        except Exception as exc:  # pragma: no cover - only on regression
            self.fail("logging raised into the caller: {0}".format(exc))

    def test_query_filters_by_minimum_level_subsystem_and_text(self) -> None:
        self.book.debug("feed", "connected")
        self.book.info("boot", "Sandwich booted")
        self.book.warning("feed", "stale ticker")
        self.book.error("feed", "ticker refresh failed")

        payload = logbook.query(self.conn, level="WARNING")
        self.assertEqual(payload["returned"], 2)
        self.assertEqual({row["level"] for row in payload["logs"]},
                         {"WARNING", "ERROR"})

        payload = logbook.query(self.conn, subsystem="feed",
                                contains="ticker")
        self.assertEqual(payload["returned"], 2)
        self.assertEqual(
            {row["message"] for row in payload["logs"]},
            {"stale ticker", "ticker refresh failed"})

        payload = logbook.query(self.conn, limit=1_000_000)
        self.assertEqual(payload["limit"], 1_000)
        self.assertEqual(payload["filters"]["level"], None)

    def test_repeating_failures_collapse_with_repeat_count(self) -> None:
        book = logbook.LogBook(self.conn, throttle_seconds=0.02)
        for _ in range(3):
            book.warning("dispatch", "dispatch unavailable",
                         {"symbol": "BTCUSD"})
        self.assertEqual(len(self.rows()), 1)
        time.sleep(0.03)
        book.warning("dispatch", "dispatch unavailable",
                     {"symbol": "BTCUSD"})
        rows = self.rows()
        self.assertEqual(len(rows), 2)
        self.assertIn('"repeat_count": 3', rows[-1][3])

    def test_query_since_id_and_limit(self) -> None:
        for index in range(5):
            self.book.info("sweep", "step {0}".format(index))
        first = logbook.query(self.conn, limit=2)
        self.assertEqual([row["message"] for row in first["logs"]],
                         ["step 4", "step 3"])
        newest_id = first["logs"][0]["id"]
        self.book.info("sweep", "step 5")
        newer = logbook.query(self.conn, since_id=newest_id)
        self.assertEqual([row["message"] for row in newer["logs"]],
                         ["step 5"])


if __name__ == "__main__":
    unittest.main()
