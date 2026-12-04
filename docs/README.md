# SANDWICH — CLOSED

**Status:** CLOSED and local files deleted on 2026-12-04
**Mode:** paper only, public data only, no private endpoints
**Final lifecycle state:** `POWER_OFF`, 0 open positions
**Final paper NAV:** 21,217.901187 USDT

Sandwich was a deterministic local paper-execution engine for crypto derivatives
on Delta Exchange India and Binance public market data. It ran live from
2026-11-20 to 2026-12-04, executed 509 closed paper trades, and was closed after
a negative forward sample.

## Final result

| Measure | Result |
|---|---|
| Closed paper trades | 509 (482 scored) |
| WIN / LOSS / SCRATCH | 41 / 425 / 16 |
| Win rate | 8.51% |
| Net P&L | **−81.533841 USDT** |
| Return on 10,000 USDT trading capital | −0.816% |
| Return on total starting NAV | −0.383% |
| Fees | 17.118029 USDT |
| Profit factor | 0.110 |
| Positive trading days | 2 of 14 |

The engine did what it was designed to do. The strategy hypothesis did not
survive contact with the market: two short-horizon strategies produced 74% of
the loss, and the SOL perpetual alone produced 66%.

## Where the record now lives

The postmortem, evidence and moved specifications live **outside this
repository** under the workspace postmortem archive:

```text
~/Dashboard/Postmortem/Sandwich/
  POSTMORTEM.md      findings, root causes, lessons and disposition
  EVIDENCE.md        raw metrics, reconciliation, daily P&L, incidents
  SHUTDOWN.md        shutdown order and deletion record
  README.md          archive guide
  documents/         governance and specification documents, incl. CHANGELOG
  evidence/          queries.sql, final_metrics.json, /api snapshots, backup zip
  environment/       archived com.sandwich.server.plist
```

Start with `~/Dashboard/Postmortem/Sandwich/POSTMORTEM.md`. The frozen
governance documents remain pinned by SHA-256 in `protected.manifest.json` and
are still mirrored under `docs/` in this repository; `docs/CHANGELOG.md` carries
the closure entry.

## Why it closed

The closure is a decision, not a crash. The engine produced negative expectancy
after costs across the full sample, including the period after the discovery
and execution-math defects were fixed. The documented `TAKE_BREAK` resume gate
(a forward sample with positive expectancy) was not met, and a dead feed thread
could leave a healthy-looking process with no market data. Continuing would
have generated more correlated observations of the same negative edge.

## Repository contents

The engine code (`app/`), tests (`tests/`), migrations (`db/`) and tooling remain
in git history and on the remote as the code archive. The root specification
files and the full changelog were moved into the Dashboard archive; their
pinned mirrors remain under `docs/`.

The local project directory, database, logs, `.env`, launchd plist and old
backup folder were deleted on 2026-12-04. No Sandwich process, port 6262
listener or launchd job remains. The final database backup is preserved at
`~/Dashboard/Postmortem/Sandwich/evidence/Sandwich-backup-20261204-094812.zip`
(SHA-256 `669bc571f405462104eed986a519a037f566ae09bd726aff59df9fe541fc90b4`).

**Do not restart this engine expecting a different result.** A revival needs a
new hypothesis, a new out-of-sample period and a hard resume gate. See
`POSTMORTEM.md` §11 in the archive.

---

*Built 2026-11-19 → closed and deleted 2026-12-04. 60 commits, 15,782 lines of
engine code, 8,753 lines of tests, 453 passing tests at closure.*
