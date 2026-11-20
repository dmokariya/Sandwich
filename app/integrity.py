"""Protected-document integrity checks.

``protected.manifest.json`` pins SHA-256 hashes for the governance documents.
Boot is fail-closed: a missing file or hash drift stops the process before it
serves a request. Re-pinning is an explicit owner action (``make pin``).
"""
from __future__ import annotations

import hashlib
import json
import pathlib
import sqlite3
from dataclasses import dataclass, field
from typing import Dict, Tuple


@dataclass(frozen=True)
class IntegrityReport:
    ok: bool
    checked: int
    failures: Tuple[str, ...] = field(default_factory=tuple)

    def as_dict(self) -> Dict[str, object]:
        return {
            "ok": self.ok,
            "checked": self.checked,
            "failures": list(self.failures),
        }


def sha256(path: pathlib.Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def check(manifest_path: pathlib.Path, root: pathlib.Path) -> IntegrityReport:
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        protected = manifest["protected"]
        if not isinstance(protected, dict):
            raise ValueError("protected must be an object")
    except (OSError, KeyError, ValueError, json.JSONDecodeError) as exc:
        return IntegrityReport(False, 0, ("manifest unreadable: {0}".format(exc),))

    failures = []
    for relative, expected in sorted(protected.items()):
        target = root / relative
        if not target.exists():
            failures.append("missing:{0}".format(relative))
        elif sha256(target) != expected:
            failures.append("hash:{0}".format(relative))
    return IntegrityReport(not failures, len(protected), tuple(failures))


def record(conn: sqlite3.Connection, report: IntegrityReport) -> None:
    """Persist the verdict. This helper never raises into the boot path."""
    try:
        conn.execute(
            "INSERT INTO constitutional_audit_log"
            " (rule_id, check_name, evaluation_result, details)"
            " VALUES ('R12', 'boot_integrity', ?, ?)",
            ("PASS" if report.ok else "VIOLATION_BLOCKED",
             json.dumps(report.as_dict(), sort_keys=True)))
        if not report.ok:
            conn.execute(
                "INSERT INTO system_logs (level, subsystem, message, metadata_json)"
                " VALUES ('CRITICAL', 'integrity',"
                " 'protected document hash mismatch', ?)",
                (json.dumps(report.as_dict(), sort_keys=True),))
    except sqlite3.Error as exc:
        from app import logbook
        logbook.log_exception(
            "integrity", "could not persist the integrity verdict", exc)
