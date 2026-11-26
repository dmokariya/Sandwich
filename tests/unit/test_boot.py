"""Boot: pragmas, schema, integrity gate, PowerGate initial state."""
from __future__ import annotations

import json
import pathlib
import sqlite3
import tempfile
import unittest
from decimal import Decimal
from unittest import mock

from app import db, main, state, web
from app.config import Settings
from app.main import create_app, start_autotrader
from app.state import Power

ROOT = pathlib.Path(__file__).resolve().parents[2]


def settings_for(tmp: pathlib.Path, manifest: pathlib.Path = None) -> Settings:
    return Settings(
        host="127.0.0.1",
        port=6262,
        db_path=tmp / "sandwich.db",
        manifest_path=manifest or (ROOT / "protected.manifest.json"),
        static_dir=ROOT / "app" / "static",
        backup_dir=tmp / "backups",
        environment={},
    )


class DatabaseBootTests(unittest.TestCase):
    def test_initialise_creates_single_power_off_row(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            conn = db.initialise(pathlib.Path(raw) / "sandwich.db")
            try:
                rows = conn.execute(
                    "SELECT COUNT(*) FROM system_state").fetchone()[0]
                current = state.load(conn)
            finally:
                conn.close()
        self.assertEqual(rows, 1)
        self.assertIs(current, Power.POWER_OFF)

    def test_initialise_is_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            path = pathlib.Path(raw) / "sandwich.db"
            db.initialise(path).close()
            conn = db.initialise(path)
            try:
                count = conn.execute(
                    "SELECT COUNT(*) FROM system_state").fetchone()[0]
                audit = conn.execute(
                    "SELECT COUNT(*) FROM constitutional_audit_log").fetchone()[0]
            finally:
                conn.close()
        self.assertEqual(count, 1)
        self.assertEqual(audit, 0)

    def test_wal_and_full_pragmas_are_applied(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            conn = db.initialise(pathlib.Path(raw) / "sandwich.db")
            try:
                pragmas = db.pragma_state(conn)
            finally:
                conn.close()
        self.assertEqual(pragmas["journal_mode"], "wal")
        self.assertEqual(pragmas["synchronous"], "2")  # FULL
        self.assertEqual(pragmas["foreign_keys"], "1")

    def test_schema_has_no_float_currency(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            conn = db.initialise(pathlib.Path(raw) / "sandwich.db")
            try:
                columns = [
                    (table, row[1], row[2])
                    for (table,) in conn.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                        " AND name NOT LIKE 'sqlite_%'")
                    for row in conn.execute("PRAGMA table_info({0})".format(table))
                ]
            finally:
                conn.close()
        financial = [
            item for item in columns
            if "rate" not in item[1].lower()
            and "version" not in item[1].lower()
            and not item[1].lower().endswith(("_at", "_ms", "_seconds", "_bytes", "_count"))
            and any(word in item[1].lower() for word in db.CURRENCY_WORDS)
        ]
        self.assertTrue(financial)
        for table, column, declared in financial:
            self.assertTrue(
                column.endswith(db.ATOMIC_SUFFIXES), (table, column))
            self.assertIn("INT", declared.upper(), (table, column, declared))
        self.assertEqual([c for c in columns if c[2].upper() == "REAL"], [])


class BootSequenceTests(unittest.TestCase):
    def test_start_autotrader_powers_on_from_off(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            conn = db.initialise(pathlib.Path(raw) / "sandwich.db")
            try:
                final = start_autotrader(conn)
                audit = [row[0] for row in conn.execute(
                    "SELECT details FROM constitutional_audit_log"
                    " WHERE check_name = 'power_gate' ORDER BY id")]
            finally:
                conn.close()
        self.assertIs(final, Power.AUTOTRADER_RUNNING)
        self.assertTrue(any("POWER_OFF->POWER_ON" in item for item in audit))
        self.assertTrue(any(
            "POWER_ON->AUTOTRADER_RUNNING" in item for item in audit))

    def test_start_autotrader_preserves_an_owner_break(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            conn = db.initialise(pathlib.Path(raw) / "sandwich.db")
            try:
                state.transition(conn, Power.POWER_ON)
                state.transition(conn, Power.AUTOTRADER_RUNNING)
                state.transition(conn, Power.TAKE_BREAK)
                final = start_autotrader(conn)
                stored = state.load(conn)
            finally:
                conn.close()
        self.assertIs(final, Power.TAKE_BREAK)
        self.assertIs(stored, Power.TAKE_BREAK)

    def test_clean_boot_starts_powered_off_and_records_integrity(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            ctx = create_app(settings_for(pathlib.Path(raw)), auto_start=False)
            try:
                snap = ctx.snapshot()
                current = state.load(ctx.conn)
                attached = (ctx.market is not None
                            and callable(ctx.lifecycle)
                            and snap["state"]["workers"] == 0)
                audit = ctx.conn.execute(
                    "SELECT COUNT(*) FROM constitutional_audit_log"
                    " WHERE check_name = 'boot_integrity'").fetchone()[0]
            finally:
                ctx.conn.close()
        self.assertIs(current, Power.POWER_OFF)
        self.assertEqual(
            ctx.market.sentinel_config.max_positions_per_underlying, 1)
        self.assertEqual(
            ctx.market.sentinel_config.max_daily_loss_pct,
            Decimal("0.0025"))
        self.assertTrue(attached)
        self.assertTrue(snap["integrity"]["ok"])
        self.assertEqual(audit, 1)

    def test_boot_seeds_paper_account(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            ctx = create_app(settings_for(pathlib.Path(raw)), auto_start=False)
            try:
                row = ctx.conn.execute(
                    "SELECT balance_micro_usdt FROM account_balances"
                    " WHERE account_id='PAPER_TRADING_MAIN'"
                    " AND currency='USDT'").fetchone()
            finally:
                ctx.conn.close()
        self.assertIsNotNone(row)
        self.assertEqual(row[0], 10_000_000_000)

    def test_shutdown_flag_starts_dirty(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            ctx = create_app(settings_for(pathlib.Path(raw)), auto_start=False)
            try:
                clean = ctx.conn.execute(
                    "SELECT shutdown_clean FROM system_state").fetchone()[0]
            finally:
                ctx.conn.close()
        self.assertEqual(clean, 0)

    def test_integrity_failure_is_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            tmp = pathlib.Path(raw)
            manifest = tmp / "manifest.json"
            manifest.write_text(json.dumps({
                "protected": {"docs/MISSING.md": "0" * 64}}), encoding="utf-8")
            with self.assertRaises(db.BootError):
                create_app(settings_for(tmp, manifest=manifest))

    def test_integrity_failure_is_audited_before_exit(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            tmp = pathlib.Path(raw)
            manifest = tmp / "manifest.json"
            manifest.write_text(json.dumps({
                "protected": {"docs/MISSING.md": "0" * 64}}), encoding="utf-8")
            with self.assertRaises(db.BootError):
                create_app(settings_for(tmp, manifest=manifest))
            conn = sqlite3.connect(str(tmp / "sandwich.db"))
            try:
                fired = conn.execute(
                    "SELECT COUNT(*) FROM constitutional_audit_log"
                    " WHERE evaluation_result = 'VIOLATION_BLOCKED'").fetchone()[0]
            finally:
                conn.close()
        self.assertEqual(fired, 1)


class StartupHandshakeTests(unittest.TestCase):
    """The port must open before the expensive warm-up starts.

    PowerStation treats an open port as the start signal. Binding after the
    seven-day hydration made it mark a healthy boot as failed and spawn a
    duplicate.
    """

    def test_create_app_can_defer_the_lifecycle_until_after_bind(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            ctx = create_app(settings_for(pathlib.Path(raw)),
                             auto_start=True, start_lifecycle=False)
            try:
                current = state.load(ctx.conn)
                workers = ctx.snapshot()["state"]["workers"]
            finally:
                ctx.conn.close()
        self.assertIs(current, Power.POWER_OFF)
        self.assertEqual(workers, 0)

    def test_serve_binds_before_it_activates_the_lifecycle(self) -> None:
        calls = []

        class FakeServer:
            def serve_forever(self) -> None:
                calls.append("serve")

            def server_close(self) -> None:
                calls.append("close")

        with tempfile.TemporaryDirectory() as raw:
            ctx = create_app(settings_for(pathlib.Path(raw)),
                             start_lifecycle=False)
            with mock.patch.object(
                    web, "build_server",
                    side_effect=lambda *_: (calls.append("bind"),
                                            FakeServer())[1]), \
                    mock.patch.object(main.signal, "signal"):
                main.serve(ctx, activate=lambda: calls.append("activate"))
        self.assertEqual(calls[:3], ["bind", "activate", "serve"])


if __name__ == "__main__":
    unittest.main()
