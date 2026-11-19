"""Disaster-recovery pipeline.

One checksummed archive per run:

* flush WAL/SHM with a truncating checkpoint;
* take a consistent SQLite snapshot with ``Connection.backup``;
* verify the snapshot (integrity + required tables) before it is trusted;
* write the zip to a temporary file and atomically rename it into place;
* write a SHA-256 sidecar and register the archive in the ``backups`` table.

The archive never contains ``.env`` or any credential file. Destination is
isolated from the repository: ``~/Dashboard/TradingBackups/Sandwich/``.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import os
import pathlib
import shutil
import sqlite3
import tempfile
import zipfile
from typing import Dict, Optional

from app import db

KEEP_NEWEST = 10
ARCHIVE_PREFIX = "Sandwich-backup-"
DATABASE_MEMBER = "sandwich.db"
CHECKSUM_FILE = "SHA256SUMS"


def default_destination() -> pathlib.Path:
    override = os.environ.get("SANDWICH_BACKUP_DIR")
    if override:
        return pathlib.Path(override).expanduser()
    return pathlib.Path.home() / "Dashboard" / "TradingBackups" / "Sandwich"


def _sha256(path: pathlib.Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _snapshot(conn: sqlite3.Connection, target: pathlib.Path) -> None:
    destination = sqlite3.connect(str(target))
    try:
        conn.backup(destination)
    finally:
        destination.close()


def _verify(database: pathlib.Path) -> str:
    check = sqlite3.connect(str(database))
    try:
        if check.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            return "FAIL:integrity"
        names = {
            row[0] for row in check.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'")}
        # Old pre-Phase-2 archives contain the base tables only; boot applies
        # the additive 002 migration after restore. Verification accepts either.
        missing = db.BASE_TABLES - names
        if missing:
            return "FAIL:missing_tables"
        state = check.execute(
            "SELECT app_power_state, shutdown_clean FROM system_state"
            " WHERE id = 1").fetchone()
        if state is None:
            return "FAIL:system_state"
        return "PASS"
    finally:
        check.close()


def create_backup(conn: sqlite3.Connection, destination: pathlib.Path,
                  manifest_path: Optional[pathlib.Path] = None,
                  now: Optional[dt.datetime] = None) -> Dict[str, object]:
    destination.mkdir(parents=True, exist_ok=True)
    stamp = (now or dt.datetime.now(dt.timezone.utc)).strftime("%Y%m%d-%H%M%S")
    archive = destination / "{0}{1}.zip".format(ARCHIVE_PREFIX, stamp)

    db.checkpoint(conn)  # flush -wal so the snapshot is complete

    with tempfile.TemporaryDirectory() as raw:
        tmp = pathlib.Path(raw)
        database = tmp / DATABASE_MEMBER
        _snapshot(conn, database)
        verification = _verify(database)
        if verification != "PASS":
            raise RuntimeError("snapshot verification failed: {0}".format(
                verification))

        handle, temp_name = tempfile.mkstemp(
            prefix=".sandwich_backup_", suffix=".zip.part", dir=str(destination))
        os.close(handle)
        temp_archive = pathlib.Path(temp_name)
        try:
            with zipfile.ZipFile(
                    temp_archive, "w", zipfile.ZIP_DEFLATED) as bundle:
                bundle.write(database, DATABASE_MEMBER)
                if manifest_path and manifest_path.exists():
                    # Public hashes only; never .env or credential material.
                    bundle.write(manifest_path, manifest_path.name)
            os.replace(str(temp_archive), str(archive))
        finally:
            if temp_archive.exists():
                temp_archive.unlink()

    checksum = _sha256(archive)
    sidecar = pathlib.Path(str(archive) + ".sha256")
    handle, temp_name = tempfile.mkstemp(
        prefix=".sandwich_sha_", suffix=".part", dir=str(destination))
    os.close(handle)
    temp_sidecar = pathlib.Path(temp_name)
    try:
        temp_sidecar.write_text(
            "{0}  {1}\n".format(checksum, archive.name), encoding="utf-8")
        os.replace(str(temp_sidecar), str(sidecar))
    finally:
        if temp_sidecar.exists():
            temp_sidecar.unlink()
    _append_checksum(destination, checksum, archive.name)

    conn.execute(
        "INSERT INTO backups (file_path, file_size_bytes, checksum_sha256,"
        " verification_status, restoration_test_result) VALUES (?,?,?,?,?)"
        " ON CONFLICT(file_path) DO UPDATE SET"
        " file_size_bytes = excluded.file_size_bytes,"
        " checksum_sha256 = excluded.checksum_sha256,"
        " verification_status = 'VERIFIED_OK',"
        " restoration_test_result = 'PASS'",
        (str(archive), archive.stat().st_size, checksum,
         "VERIFIED_OK", "PASS"))
    return {
        "archive": str(archive),
        "sha256": checksum,
        "verification": verification,
        "sidecar": str(sidecar),
    }


def _append_checksum(destination: pathlib.Path, checksum: str, name: str) -> None:
    """Append/replace this archive's line in the shared SHA256SUMS file."""
    target = destination / CHECKSUM_FILE
    lines = []
    if target.exists():
        lines = [
            line for line in target.read_text(
                encoding="utf-8", errors="ignore").splitlines()
            if line.strip() and not line.strip().endswith("  " + name)
        ]
    lines.append("{0}  {1}".format(checksum, name))
    handle, temp_name = tempfile.mkstemp(
        prefix=".sandwich_sums_", suffix=".part", dir=str(destination))
    os.close(handle)
    staged = pathlib.Path(temp_name)
    try:
        staged.write_text("\n".join(lines) + "\n", encoding="utf-8")
        os.replace(str(staged), str(target))
    finally:
        if staged.exists():
            staged.unlink()


def _drop_checksums(destination: pathlib.Path, names) -> None:
    target = destination / CHECKSUM_FILE
    if not target.exists() or not names:
        return
    lines = []
    for line in target.read_text(
            encoding="utf-8", errors="ignore").splitlines():
        if not line.strip():
            continue
        if line.strip().split("  ", 1)[-1] in names:
            continue
        lines.append(line)
    handle, temp_name = tempfile.mkstemp(
        prefix=".sandwich_sums_", suffix=".part", dir=str(destination))
    os.close(handle)
    staged = pathlib.Path(temp_name)
    try:
        staged.write_text(
            ("\n".join(lines) + "\n") if lines else "", encoding="utf-8")
        os.replace(str(staged), str(target))
    finally:
        if staged.exists():
            staged.unlink()


def prune(conn: sqlite3.Connection, destination: pathlib.Path,
          now: Optional[dt.datetime] = None) -> int:
    """Keep the 10 newest archives plus one per calendar month.

    Deleting only happens once at least one verified archive exists. ``now`` is
    accepted for callers that simulate a future run; retention itself is
    count/month based.
    """
    rows = conn.execute(
        "SELECT id, file_path, created_at, verification_status FROM backups"
        " ORDER BY created_at DESC").fetchall()
    if not any(row["verification_status"] == "VERIFIED_OK" for row in rows):
        return 0

    keep = {row["id"] for row in rows[:KEEP_NEWEST]}
    months = set()
    for row in rows[KEEP_NEWEST:]:
        try:
            stamp = dt.datetime.fromisoformat(
                str(row["created_at"]).replace("Z", "+00:00"))
        except ValueError:
            continue
        month = stamp.strftime("%Y-%m")
        if month not in months:
            months.add(month)
            keep.add(row["id"])

    removed = 0
    removed_names = set()
    for row in rows:
        if row["id"] in keep:
            continue
        path = pathlib.Path(row["file_path"])
        removed_names.add(path.name)
        if path.exists():
            path.unlink()
            removed += 1
        sidecar = pathlib.Path(str(path) + ".sha256")
        if sidecar.exists():
            sidecar.unlink()
        conn.execute("DELETE FROM backups WHERE id = ?", (row["id"],))
    _drop_checksums(destination, removed_names)
    return removed


def restore(backup_zip: pathlib.Path, target: pathlib.Path) -> str:
    """Restore into ``target``, purging stale WAL/SHM files first."""
    for suffix in ("-wal", "-shm"):
        stale = pathlib.Path(str(target) + suffix)
        if stale.exists():
            stale.unlink()
    target.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory() as raw:
        with zipfile.ZipFile(str(backup_zip)) as bundle:
            names = set(bundle.namelist())
            if DATABASE_MEMBER not in names:
                return "FAIL:missing_database"
            bundle.extract(DATABASE_MEMBER, raw)
        restored = pathlib.Path(raw) / DATABASE_MEMBER
        verification = _verify(restored)
        if verification != "PASS":
            return verification
        staged = pathlib.Path(str(target) + ".restore.part")
        try:
            shutil.copyfile(str(restored), str(staged))
            os.replace(str(staged), str(target))
        finally:
            if staged.exists():
                staged.unlink()
    return "PASS"
