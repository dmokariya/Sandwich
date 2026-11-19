#!/usr/bin/env python3
"""Materialise the canonical DDL from docs/DATABASE_SCHEMA.md.

The Markdown document owns the SQL. This tool never edits the document; it only
writes the generated migration that the application executes.

Usage:
    python3 tools/ci/sync_schema.py           # write db/migrations/001_schema.sql
    python3 tools/ci/sync_schema.py --check   # exit 1 when the migration is stale
"""
from __future__ import annotations

import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
SOURCE = ROOT / "docs" / "DATABASE_SCHEMA.md"
TARGET = ROOT / "db" / "migrations" / "001_schema.sql"

HEADER = """-- GENERATED FILE - DO NOT EDIT BY HAND.
-- Source: docs/DATABASE_SCHEMA.md (single canonical DDL, T-DOC-07)
-- Regenerate: python3 tools/ci/sync_schema.py
-- Verify:     python3 tools/ci/sync_schema.py --check
--
-- The canonical document is the authority. A hand edit here is a defect and the
-- CI gate fails on the next run.

"""

EXPECTED_TABLES = 8


def extract() -> str:
    text = SOURCE.read_text(encoding="utf-8")
    marker = "## 3. FULL DDL"
    if marker not in text:
        raise SystemExit("cannot find {0!r} in {1}".format(marker, SOURCE))
    blocks = re.findall(r"```sql\n(.*?)\n```", text[text.index(marker):], re.S)
    if len(blocks) != 1:
        raise SystemExit(
            "expected exactly one sql block after {0!r}, found {1}".format(
                marker, len(blocks)))
    ddl = blocks[0].strip("\n")
    tables = ddl.count("CREATE TABLE")
    if tables != EXPECTED_TABLES:
        raise SystemExit(
            "expected {0} CREATE TABLE statements, found {1}".format(
                EXPECTED_TABLES, tables))
    return HEADER + ddl + "\n"


def main(argv) -> int:
    body = extract()
    if "--check" in argv:
        current = TARGET.read_text(encoding="utf-8") if TARGET.exists() else ""
        if current != body:
            print("FAIL migration drift: {0}".format(TARGET.relative_to(ROOT)))
            return 1
        print("PASS migration in sync with {0}".format(SOURCE.relative_to(ROOT)))
        return 0
    TARGET.parent.mkdir(parents=True, exist_ok=True)
    TARGET.write_text(body, encoding="utf-8")
    print("wrote {0} ({1} lines)".format(
        TARGET.relative_to(ROOT), len(body.splitlines())))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
