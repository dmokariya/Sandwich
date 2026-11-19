#!/usr/bin/env python3
"""Re-pin SHA-256 hashes for the protected governance documents.

This is an explicit owner action. Run it only after a deliberate amendment, and
commit the manifest change with an amendment note.

Usage: python3 tools/ci/pin_manifest.py
"""
from __future__ import annotations

import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.integrity import sha256  # noqa: E402
MANIFEST = ROOT / "protected.manifest.json"

PROTECTED = (
    "docs/SANDWICH_CONSTITUTION.md",
    "docs/PROJECT_OVERVIEW.md",
    "docs/LEARNING_ENGINE.md",
    "docs/RISK_MANAGEMENT.md",
    "docs/MARKET_REGIMES.md",
    "docs/ARCHITECTURE.md",
    "docs/DECISIONS.md",
    "docs/OPEN_QUESTIONS.md",
    "docs/DATABASE_SCHEMA.md",
    "docs/AGENTS.md",
    "docs/STRATEGY_SPECIFICATION.md",
    "docs/EXECUTION_SPECIFICATION.md",
    "docs/INSTRUMENT_UNIVERSE.md",
    "docs/DATA_INTEGRITY.md",
    "app/static/favicon.svg",
    "app/static/logo.svg",
    "app/static/style.css",
    "app/static/app.js",
    "app/templates/index.html",
)


def main() -> int:
    protected = {}
    for relative in PROTECTED:
        target = ROOT / relative
        if not target.exists():
            raise SystemExit("missing protected file: {0}".format(relative))
        protected[relative] = sha256(target)

    manifest = {
        "note": ("Pinned SHA-256 hashes for frozen governance documents. "
                 "Update only with an owner amendment and `make pin`."),
        "version": "5.0.0",
        "protected": protected,
    }
    MANIFEST.write_text(
        json.dumps(manifest, indent=2, sort_keys=False) + "\n", encoding="utf-8")
    print("pinned {0} document(s) in {1}".format(
        len(protected), MANIFEST.relative_to(ROOT)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
