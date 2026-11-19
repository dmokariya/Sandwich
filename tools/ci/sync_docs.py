#!/usr/bin/env python3
"""Keep root specification files and their docs/ mirrors byte-identical.

Usage:
    python3 tools/ci/sync_docs.py           # copy every root *.md into docs/
    python3 tools/ci/sync_docs.py --check   # exit 1 on drift
"""
from __future__ import annotations

import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
DOCS = ROOT / "docs"


def root_documents():
    return sorted(p for p in ROOT.glob("*.md") if p.is_file())


def main(argv) -> int:
    DOCS.mkdir(parents=True, exist_ok=True)
    documents = root_documents()
    if "--check" in argv:
        drifted = []
        for source in documents:
            mirror = DOCS / source.name
            if not mirror.exists() or source.read_bytes() != mirror.read_bytes():
                drifted.append(source.name)
        if drifted:
            print("FAIL mirror drift: {0}".format(", ".join(drifted)))
            return 1
        print("PASS {0}/{0} root documents mirrored byte-identically".format(
            len(documents)))
        return 0

    for source in documents:
        mirror = DOCS / source.name
        mirror.write_bytes(source.read_bytes())
    print("mirrored {0} document(s) into docs/".format(len(documents)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
