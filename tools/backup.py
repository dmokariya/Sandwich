#!/usr/bin/env python3
"""Create one verified backup archive for Sandwich.

Usage:
    python3 tools/backup.py [--destination PATH]
"""
from __future__ import annotations

import argparse
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import backup, db  # noqa: E402
from app.config import ROOT as APP_ROOT, load_settings  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--destination", type=pathlib.Path, default=None)
    args = parser.parse_args()

    settings = load_settings()
    destination = args.destination or settings.backup_dir
    conn = db.initialise(settings.db_path)
    try:
        result = backup.create_backup(
            conn, destination, APP_ROOT / "protected.manifest.json")
        pruned = backup.prune(conn, destination)
    finally:
        conn.close()

    print("backup: {0}".format(result["archive"]))
    print("sha256: {0}".format(result["sha256"]))
    print("verification: {0}  pruned: {1}".format(
        result["verification"], pruned))
    return 0 if result["verification"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
