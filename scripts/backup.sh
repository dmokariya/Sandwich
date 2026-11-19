#!/usr/bin/env bash
# Sandwich backup entry point. Canonical rules:
# ~/Dashboard/TradingBackups/BACKUP-RULES.md
# Project details: BACKUP.md
set -euo pipefail
cd "$(dirname "$0")/.."
exec python3 tools/backup.py "$@"
