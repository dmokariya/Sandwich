#!/usr/bin/env bash
# One-shot liveness check for Sandwich.
#
# Install as a launchd job (every 60 s): make watchdog-install
# Or schedule the one-shot manually, for example every minute:
#   * * * * * /Users/dinesh/Documents/Apps/Sandwich/scripts/watchdog.sh
#
# If /api/health does not answer within five seconds, the process listening on
# 127.0.0.1:6262 is killed and one fresh instance is started. Only port 6262 is
# touched; other projects on this machine are never signalled.
set -u

export PATH="/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin"
cd "$(dirname "$0")/.." || exit 1

if curl -fsS -m 5 http://127.0.0.1:6262/api/health >/dev/null 2>&1; then
    exit 0
fi

pids="$(lsof -t -iTCP:6262 -sTCP:LISTEN 2>/dev/null || true)"
for pid in $pids; do
    [ -n "$pid" ] || continue
    kill -KILL "$pid" 2>/dev/null || true
done

sleep 2
nohup python3 -m app.main >> logs/console.log 2>&1 &
echo "watchdog: restarted Sandwich (old pids: ${pids:-none})" >> logs/watchdog.log
exit 0
