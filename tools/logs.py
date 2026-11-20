#!/usr/bin/env python3
"""Read the durable Sandwich operational log.

Examples::

    python3 tools/logs.py --limit 50
    python3 tools/logs.py --level ERROR --tracebacks
    python3 tools/logs.py --subsystem feed --since-id 120
    python3 tools/logs.py --contains hydration --json

The database is opened read-only; this tool never writes to the ledger.
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sqlite3
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import logbook  # noqa: E402


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Query Sandwich system_logs newest-first.")
    parser.add_argument("--db", default=str(ROOT / "data" / "sandwich.db"),
                        help="SQLite database path")
    parser.add_argument("--level", default=None,
                        help="minimum severity: DEBUG, INFO, WARNING, ERROR, CRITICAL")
    parser.add_argument("--subsystem", default=None,
                        help="exact subsystem, e.g. feed, sweep, web, learning")
    parser.add_argument("--contains", default=None,
                        help="substring match on the message")
    parser.add_argument("--since-id", type=int, default=None,
                        help="only rows newer than this id")
    parser.add_argument("--limit", type=int, default=100,
                        help="maximum rows (1-1000, default 100)")
    parser.add_argument("--tracebacks", action="store_true",
                        help="print stored tracebacks below each row")
    parser.add_argument("--json", action="store_true",
                        help="emit the raw JSON payload")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    path = pathlib.Path(args.db).expanduser()
    if not path.exists():
        print("no database at {0}".format(path), file=sys.stderr)
        return 2
    conn = sqlite3.connect(
        "file:{0}?mode=ro".format(path), uri=True, timeout=10.0)
    conn.row_factory = sqlite3.Row
    try:
        payload = logbook.query(
            conn, level=args.level, subsystem=args.subsystem,
            contains=args.contains, limit=args.limit,
            since_id=args.since_id)
    finally:
        conn.close()

    if args.json:
        print(json.dumps(payload, indent=2, sort_keys=True, default=str))
        return 0

    filters = payload["filters"]
    shown = ", ".join(
        "{0}={1}".format(key, value)
        for key, value in filters.items() if value is not None) or "none"
    print("{0} row(s); filters: {1}".format(payload["returned"], shown))
    for row in payload["logs"]:
        print("{id:>7}  {created_at}  {level:<8} {subsystem:<12} {message}".format(
            **row))
        metadata = row.get("metadata") or {}
        detail = metadata.get("detail")
        if detail:
            print("         detail: {0}".format(detail))
        if args.tracebacks and metadata.get("traceback"):
            for line in str(metadata["traceback"]).rstrip().splitlines():
                print("         | " + line)
        elif metadata.get("error_type"):
            print("         {0}: {1}".format(
                metadata["error_type"], metadata.get("error", "")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
