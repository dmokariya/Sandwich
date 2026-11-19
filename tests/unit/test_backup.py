"""Backup: checkpoint, atomic zip, checksum, restore, no secrets."""
from __future__ import annotations

import datetime as dt
import pathlib
import sqlite3
import tempfile
import unittest
import zipfile

from app import backup, db

ROOT = pathlib.Path(__file__).resolve().parents[2]


class BackupTests(unittest.TestCase):
    def setUp(self) -> None:
        self._raw = tempfile.TemporaryDirectory()
        self.tmp = pathlib.Path(self._raw.name)
        self.db_path = self.tmp / "data" / "sandwich.db"
        self.conn = db.initialise(self.db_path)
        self.conn.execute(
            "INSERT INTO ledger_entries (entry_type, amount_paise,"
            " balance_after_paise, description) VALUES ('TEST', 12500, 12500,"
            " 'integer currency only')")

    def tearDown(self) -> None:
        self.conn.close()
        self._raw.cleanup()

    def test_create_backup_is_verified_and_checksummed(self) -> None:
        destination = self.tmp / "backups"
        result = backup.create_backup(
            self.conn, destination, ROOT / "protected.manifest.json")
        archive = pathlib.Path(result["archive"])
        sidecar = pathlib.Path(result["sidecar"])

        self.assertTrue(archive.exists())
        self.assertTrue(sidecar.exists())
        self.assertEqual(result["verification"], "PASS")
        self.assertIn(result["sha256"], sidecar.read_text(encoding="utf-8"))
        sums = (destination / backup.CHECKSUM_FILE).read_text(encoding="utf-8")
        self.assertIn(result["sha256"], sums)
        self.assertIn(archive.name, sums)

        with zipfile.ZipFile(str(archive)) as bundle:
            names = set(bundle.namelist())
        self.assertIn("sandwich.db", names)
        self.assertIn("protected.manifest.json", names)
        self.assertFalse(any(name.endswith(".env") for name in names))
        self.assertFalse(any("-wal" in name or "-shm" in name for name in names))

    def test_backup_is_registered(self) -> None:
        result = backup.create_backup(self.conn, self.tmp / "backups")
        row = self.conn.execute(
            "SELECT verification_status, restoration_test_result, checksum_sha256"
            " FROM backups WHERE file_path = ?", (result["archive"],)).fetchone()
        self.assertEqual(row["verification_status"], "VERIFIED_OK")
        self.assertEqual(row["restoration_test_result"], "PASS")
        self.assertEqual(row["checksum_sha256"], result["sha256"])

    def test_restore_round_trip_keeps_integer_ledger(self) -> None:
        result = backup.create_backup(self.conn, self.tmp / "backups")
        restored = self.tmp / "restore" / "sandwich.db"
        self.assertEqual(
            backup.restore(pathlib.Path(result["archive"]), restored), "PASS")
        check = sqlite3.connect(str(restored))
        try:
            amount = check.execute(
                "SELECT amount_paise FROM ledger_entries").fetchone()[0]
        finally:
            check.close()
        self.assertEqual(amount, 12500)

    def test_restore_purges_stale_wal_and_shm(self) -> None:
        result = backup.create_backup(self.conn, self.tmp / "backups")
        restored = self.tmp / "restore" / "sandwich.db"
        restored.parent.mkdir(parents=True, exist_ok=True)
        for suffix in ("-wal", "-shm"):
            pathlib.Path(str(restored) + suffix).write_bytes(b"stale")
        self.assertEqual(
            backup.restore(pathlib.Path(result["archive"]), restored), "PASS")
        self.assertFalse(pathlib.Path(str(restored) + "-wal").exists())
        self.assertFalse(pathlib.Path(str(restored) + "-shm").exists())

    def test_prune_keeps_ten_plus_monthly_and_cleans_sums(self) -> None:
        destination = self.tmp / "backups"
        destination.mkdir()
        lines = []
        paths = []
        for day in range(1, 14):
            name = "Sandwich-backup-202601{0:02d}-000000.zip".format(day)
            path = destination / name
            path.write_bytes(b"archive")
            paths.append(path)
            lines.append("abc  {0}".format(name))
            self.conn.execute(
                "INSERT INTO backups (file_path, file_size_bytes,"
                " checksum_sha256, verification_status, restoration_test_result,"
                " created_at) VALUES (?,?,?,?,?,?)",
                (str(path), 1, "abc", "VERIFIED_OK", "PASS",
                 "2026-01-{0:02d}T00:00:00.000Z".format(day)))
        (destination / backup.CHECKSUM_FILE).write_text(
            "\n".join(lines) + "\n", encoding="utf-8")

        removed = backup.prune(self.conn, destination)

        self.assertEqual(removed, 2)
        self.assertFalse(paths[0].exists())
        self.assertFalse(paths[1].exists())
        self.assertTrue(paths[2].exists())
        sums = (destination / backup.CHECKSUM_FILE).read_text(encoding="utf-8")
        self.assertNotIn(paths[0].name, sums)
        self.assertNotIn(paths[1].name, sums)
        self.assertIn(paths[2].name, sums)

    def test_prune_keeps_newest_verified_archive(self) -> None:
        result = backup.create_backup(self.conn, self.tmp / "backups")
        archive = pathlib.Path(result["archive"])
        removed = backup.prune(
            self.conn, self.tmp / "backups",
            now=dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=90))
        self.assertEqual(removed, 0)
        self.assertTrue(archive.exists())


if __name__ == "__main__":
    unittest.main()
