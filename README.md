# SANDWICH — CLOSED

**Status:** CLOSED on 2026-12-04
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

## Read the closure record first

Everything that matters is under [`postmortem/`](postmortem/README.md):

- [`postmortem/POSTMORTEM.md`](postmortem/POSTMORTEM.md) — findings, root
  causes, lessons and disposition.
- [`postmortem/EVIDENCE.md`](postmortem/EVIDENCE.md) — raw metrics,
  reconciliation, daily P&L and operational incidents.
- [`postmortem/evidence/queries.sql`](postmortem/evidence/queries.sql) — every
  figure reproduced from the database.
- [`postmortem/documents/`](postmortem/documents/) — the moved governance and
  specification documents, including the full changelog.

## Why it closed

The closure is a decision, not a crash. The engine produced negative expectancy
after costs across the full sample, including the period after the discovery
and execution-math defects were fixed. The documented `TAKE_BREAK` resume gate
(a forward sample with positive expectancy) was not met, and a dead feed thread
could leave a healthy-looking process with no market data. Continuing would
have generated more correlated observations of the same negative edge.

## What remains

The engine code (`app/`), tests (`tests/`), migrations (`db/`), static assets and
tooling remain in the repository as an archive. Frozen governance documents are
still pinned in `protected.manifest.json` under `docs/`. The database and logs
are local and ignored by git.

**Do not restart this engine expecting a different result.** A revival needs a
new hypothesis, a new out-of-sample period and a hard resume gate. See
`postmortem/POSTMORTEM.md` §11.

---

*Built 2026-11-19 → archived 2026-12-04. 60 commits, 15,782 lines of engine
code, 8,753 lines of tests, 453 passing tests at closure.*
