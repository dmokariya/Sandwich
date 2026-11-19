#!/usr/bin/env python3
"""Materialise the canonical DDL from docs/DATABASE_SCHEMA.md.

The Markdown document owns the SQL. This tool never edits the document; it only
writes the generated migrations that the application executes.

Usage:
    python3 tools/ci/sync_schema.py           # write 001 and 002
    python3 tools/ci/sync_schema.py --check   # exit 1 when either is stale
"""
from __future__ import annotations

import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
SOURCE = ROOT / "docs" / "DATABASE_SCHEMA.md"
TARGET_001 = ROOT / "db" / "migrations" / "001_schema.sql"
TARGET_002 = ROOT / "db" / "migrations" / "002_crypto_ledger.sql"
TARGET_003 = ROOT / "db" / "migrations" / "003_underlying_check.sql"
TARGET_004 = ROOT / "db" / "migrations" / "004_engine_expansion.sql"
TARGET_005 = ROOT / "db" / "migrations" / "005_multi_asset_check.sql"
TARGET_006 = ROOT / "db" / "migrations" / "006_quote_currency.sql"

HEADER_001 = """-- GENERATED FILE - DO NOT EDIT BY HAND.
-- Source: docs/DATABASE_SCHEMA.md (single canonical DDL, T-DOC-07)
-- Regenerate: python3 tools/ci/sync_schema.py
-- Verify:     python3 tools/ci/sync_schema.py --check
--
-- The canonical document is the authority. A hand edit here is a defect and the
-- CI gate fails on the next run.

"""

HEADER_002 = """-- GENERATED FILE - DO NOT EDIT BY HAND.
-- Source: docs/DATABASE_SCHEMA.md §6 (Phase 2 crypto ledger, T-DOC-07)
-- Regenerate: python3 tools/ci/sync_schema.py
-- Verify:     python3 tools/ci/sync_schema.py --check
--
-- Additive migration. Do not drop or rewrite the 001 base schema.
-- It seeds exactly 120 strategy/regime buckets.

"""

HEADER_003 = """-- GENERATED FILE - DO NOT EDIT BY HAND.
-- Source: docs/DATABASE_SCHEMA.md §6.2 (universe widening, T-DOC-07)
-- Regenerate: python3 tools/ci/sync_schema.py
-- Verify:     python3 tools/ci/sync_schema.py --check
--
-- Owner amendment 2.0.0. Widens the four "underlying" CHECK constraints to
-- the Annex A register (BTC, ETH, SOL, XRP) and adds the SPOT instrument class
-- plus the venue quote currency by copy-and-rename. Every row is preserved;
-- indexes and triggers are recreated verbatim. app/db.py applies this migration
-- only when any register table still lacks the amendment tokens, and the whole
-- script runs in one transaction.

"""

HEADER_004 = """-- GENERATED FILE - DO NOT EDIT BY HAND.
-- Source: docs/DATABASE_SCHEMA.md §6.3 (engine expansion, T-DOC-07)
-- Regenerate: python3 tools/ci/sync_schema.py
-- Verify:     python3 tools/ci/sync_schema.py --check
--
-- Owner amendment 2.0.0. Additive tables for directional assessments, signal
-- idempotency, the rejection funnel, automatic exits, funding, bucket events
-- and the venue capability matrix. No existing object is altered.

"""

EXPECTED_TABLES_001 = 8
EXPECTED_TABLES_002 = 12
EXPECTED_TABLES_003 = 4
EXPECTED_TABLES_004 = 16
EXPECTED_TABLES_005 = 3
EXPECTED_TABLES_006 = 2


def _section(text: str, start_marker: str, end_marker: str | None) -> str:
    start = text.index(start_marker)
    end = text.index(end_marker, start) if end_marker else len(text)
    return text[start:end]


def _extract(section: str, label: str, expected: int) -> str:
    blocks = re.findall(r"```sql\n(.*?)\n```", section, re.S)
    if len(blocks) != 1:
        raise SystemExit(
            "expected exactly one sql block in {0}, found {1}".format(
                label, len(blocks)))
    ddl = blocks[0].strip("\n")
    tables = ddl.count("CREATE TABLE")
    if tables != expected:
        raise SystemExit(
            "expected {0} CREATE TABLE statements in {1}, found {2}".format(
                expected, label, tables))
    return ddl


def extract_001() -> str:
    text = SOURCE.read_text(encoding="utf-8")
    section = _section(text, "## 3. FULL DDL", "## 4. INVARIANTS")
    return HEADER_001 + _extract(section, "§3 FULL DDL", EXPECTED_TABLES_001) + "\n"


def extract_002() -> str:
    text = SOURCE.read_text(encoding="utf-8")
    section = _section(text, "## 6. PHASE 2 DDL", "### 6.1 Migration rules")
    return HEADER_002 + _extract(section, "§6 PHASE 2 DDL", EXPECTED_TABLES_002) + "\n"


def extract_003() -> str:
    text = SOURCE.read_text(encoding="utf-8")
    section = _section(text, "### 6.2 Universe widening", "### 6.3 Engine expansion (migration 004)")
    return HEADER_003 + _extract(
        section, "§6.2 UNIVERSE WIDENING", EXPECTED_TABLES_003) + "\n"


HEADER_005 = """-- GENERATED FILE - DO NOT EDIT BY HAND.
-- Source: docs/DATABASE_SCHEMA.md §6.4 (multi-asset widening, T-DOC-07)
-- Regenerate: python3 tools/ci/sync_schema.py
-- Verify:     python3 tools/ci/sync_schema.py --check
--
-- Amendment 3.0.0. Rebuilds the three append-only event tables whose old
-- underlying CHECK was limited to four assets. Every row is preserved.

"""


def extract_004() -> str:
    text = SOURCE.read_text(encoding="utf-8")
    section = _section(text, "### 6.3 Engine expansion (migration 004)",
                       "### 6.4 Multi-asset event tables")
    return HEADER_004 + _extract(
        section, "§6.3 ENGINE EXPANSION", EXPECTED_TABLES_004) + "\n"


HEADER_006 = """-- GENERATED FILE - DO NOT EDIT BY HAND.
-- Source: docs/DATABASE_SCHEMA.md §6.5 (quote-currency widening, T-DOC-07)
-- Regenerate: python3 tools/ci/sync_schema.py
-- Verify:     python3 tools/ci/sync_schema.py --check

"""


def extract_006() -> str:
    text = SOURCE.read_text(encoding="utf-8")
    section = _section(text, "### 6.5 Quote-currency widening", None)
    return HEADER_006 + _extract(
        section, "§6.5 QUOTE-CURRENCY WIDENING", EXPECTED_TABLES_006) + "\n"


def extract_005() -> str:
    text = SOURCE.read_text(encoding="utf-8")
    section = _section(text, "### 6.4 Multi-asset event tables",
                       "### 6.5 Quote-currency widening")
    return HEADER_005 + _extract(
        section, "§6.4 MULTI-ASSET EVENT TABLES", EXPECTED_TABLES_005) + "\n"


def main(argv) -> int:
    bodies = ((TARGET_001, extract_001()), (TARGET_002, extract_002()),
              (TARGET_003, extract_003()), (TARGET_004, extract_004()),
              (TARGET_005, extract_005()), (TARGET_006, extract_006()))
    if "--check" in argv:
        failed = False
        for target, body in bodies:
            current = target.read_text(encoding="utf-8") if target.exists() else ""
            if current != body:
                print("FAIL migration drift: {0}".format(target.relative_to(ROOT)))
                failed = True
        if failed:
            return 1
        print("PASS migrations in sync with {0}".format(SOURCE.relative_to(ROOT)))
        return 0

    for target, body in bodies:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body, encoding="utf-8")
        print("wrote {0} ({1} lines)".format(
            target.relative_to(ROOT), len(body.splitlines())))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
