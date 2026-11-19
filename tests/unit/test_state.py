"""PowerGate: pure rules, persistence, database guard, idle behaviour."""
from __future__ import annotations

import pathlib
import re
import sqlite3
import tempfile
import threading
import unittest

from app import db, state, web
from app.config import Settings
from app.state import Power, TransitionError, background_workers_allowed, next_state

ROOT = pathlib.Path(__file__).resolve().parents[2]


def add_position(conn: sqlite3.Connection, status: str = "OPEN") -> None:
    conn.execute(
        "INSERT INTO positions (reference, status, quantity, closed_at)"
        " VALUES (?,?,?,?)",
        ("P-1", status, 1,
         "2026-11-19T10:00:00.000Z" if status == "CLOSED" else None))


class PureTransitionTests(unittest.TestCase):
    def test_off_to_on_and_back_with_flat_book(self) -> None:
        self.assertIs(next_state(Power.POWER_OFF, Power.POWER_ON, 0), Power.POWER_ON)
        self.assertIs(next_state(Power.POWER_ON, Power.POWER_OFF, 0), Power.POWER_OFF)

    def test_running_and_break_edges(self) -> None:
        self.assertIs(next_state(
            Power.POWER_ON, Power.AUTOTRADER_RUNNING, 0), Power.AUTOTRADER_RUNNING)
        self.assertIs(next_state(
            Power.AUTOTRADER_RUNNING, Power.TAKE_BREAK, 2), Power.TAKE_BREAK)
        self.assertIs(next_state(
            Power.TAKE_BREAK, Power.POWER_ON, 0), Power.POWER_ON)

    def test_identical_transition_is_idempotent(self) -> None:
        for power in Power:
            self.assertIs(next_state(power, power, 0), power)

    def test_power_off_refused_with_active_positions(self) -> None:
        with self.assertRaises(TransitionError):
            next_state(Power.POWER_ON, Power.POWER_OFF, 1)
        with self.assertRaises(TransitionError):
            next_state(Power.AUTOTRADER_RUNNING, Power.POWER_OFF, 3)
        with self.assertRaises(TransitionError):
            next_state(Power.TAKE_BREAK, Power.POWER_OFF, 1)

    def test_illegal_edges_are_refused(self) -> None:
        with self.assertRaises(TransitionError):
            next_state(Power.POWER_OFF, Power.AUTOTRADER_RUNNING, 0)
        with self.assertRaises(TransitionError):
            next_state(Power.TAKE_BREAK, Power.AUTOTRADER_RUNNING, 0)

    def test_workers_only_allowed_while_running(self) -> None:
        self.assertTrue(background_workers_allowed(Power.AUTOTRADER_RUNNING))
        self.assertFalse(background_workers_allowed(Power.POWER_OFF))
        self.assertFalse(background_workers_allowed(Power.POWER_ON))
        self.assertFalse(background_workers_allowed(Power.TAKE_BREAK))

    def test_timestamp_is_iso8601_utc(self) -> None:
        pattern = r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$"
        self.assertRegex(state.now_iso(), re.compile(pattern))


class PersistedStateTests(unittest.TestCase):
    def setUp(self) -> None:
        self._raw = tempfile.TemporaryDirectory()
        self.tmp = pathlib.Path(self._raw.name)
        self.conn = db.initialise(self.tmp / "sandwich.db")

    def tearDown(self) -> None:
        self.conn.close()
        self._raw.cleanup()

    def test_transition_persists_and_audits(self) -> None:
        state.transition(self.conn, Power.POWER_ON)
        self.assertIs(state.load(self.conn), Power.POWER_ON)
        audit = self.conn.execute(
            "SELECT rule_id, check_name, evaluation_result, details"
            " FROM constitutional_audit_log").fetchall()
        self.assertEqual(len(audit), 1)
        self.assertEqual(audit[0]["rule_id"], "R01")
        self.assertEqual(audit[0]["evaluation_result"], "PASS")
        self.assertEqual(audit[0]["details"], "POWER_OFF->POWER_ON")

    def test_power_off_blocked_by_active_position(self) -> None:
        state.transition(self.conn, Power.POWER_ON)
        add_position(self.conn)
        with self.assertRaises(TransitionError):
            state.transition(self.conn, Power.POWER_OFF)
        self.assertIs(state.load(self.conn), Power.POWER_ON)

    def test_database_trigger_blocks_bypass(self) -> None:
        state.transition(self.conn, Power.POWER_ON)
        add_position(self.conn)
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute(
                "UPDATE system_state SET app_power_state = 'POWER_OFF' WHERE id = 1")

    def test_closed_position_allows_power_off(self) -> None:
        state.transition(self.conn, Power.POWER_ON)
        add_position(self.conn, status="CLOSED")
        self.assertIs(state.transition(self.conn, Power.POWER_OFF), Power.POWER_OFF)

    def test_closing_requires_timestamp(self) -> None:
        add_position(self.conn)
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute(
                "UPDATE positions SET status = 'CLOSED' WHERE reference = 'P-1'")

    def test_concurrent_transitions_are_serialized(self) -> None:
        settings = Settings(
            host="127.0.0.1", port=6262, db_path=self.tmp / "sandwich.db",
            manifest_path=ROOT / "protected.manifest.json",
            static_dir=ROOT / "app" / "static",
            backup_dir=self.tmp / "backups", environment={})
        ctx = web.Context(self.conn, settings, {"ok": True})
        errors = []

        def worker(power: Power) -> None:
            try:
                ctx.set_state(power.value)
            except Exception as exc:  # pragma: no cover - regression guard
                errors.append(exc)

        threads = [
            threading.Thread(target=worker, args=(Power.POWER_ON if i % 2 == 0
                                                  else Power.POWER_OFF,))
            for i in range(8)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(5)

        self.assertEqual(errors, [])
        self.assertIn(state.load(self.conn),
                      (Power.POWER_ON, Power.AUTOTRADER_RUNNING,
                       Power.POWER_OFF))
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM constitutional_audit_log"
            " WHERE check_name = 'power_gate'").fetchone()[0] > 0, True)

    def test_ledger_and_audit_are_append_only(self) -> None:
        self.conn.execute(
            "INSERT INTO ledger_entries (entry_type, amount_paise,"
            " balance_after_paise, description) VALUES ('TEST', 100, 100, 'x')")
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute("UPDATE ledger_entries SET amount_paise = 200")
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute("DELETE FROM ledger_entries")


if __name__ == "__main__":
    unittest.main()
