#!/usr/bin/env bash
# One-shot liveness check for Sandwich.
#
# Read-only by contract: PowerStation is the only thing that starts or stops
# apps. This script never kills a process and never starts one. It reports the
# current health verdict and exits non-zero when 127.0.0.1:6262 is unhealthy.
#
# Usage:
#   make watchdog
#   bash scripts/watchdog.sh
set -u

cd "$(dirname "$0")/.." || exit 1

URL="http://127.0.0.1:6262/api/health"

if body="$(curl -fsS -m 5 "$URL" 2>/dev/null)"; then
    echo "watchdog: healthy $URL"
    echo "$body"
    exit 0
fi

echo "watchdog: unhealthy $URL" >&2
printf '%s watchdog: unhealthy %s\n' \
    "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$URL" >> logs/watchdog.log
exit 1
