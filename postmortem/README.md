# SANDWICH — POSTMORTEM ARCHIVE

This folder is the closing record of the Sandwich paper-trading project. It is
the first place to look after the repository was archived on 2026-12-04.

## Read in this order

1. **`POSTMORTEM.md`** — what was built, what it did with real market data,
   what it earned and lost, why it is closed, and what to carry forward.
2. **`EVIDENCE.md`** — raw counts, reconciliation, concentration, daily P&L,
   incidents and verification results.
3. **`evidence/queries.sql`** — every figure reproduced from
   `data/sandwich.db`.
4. **`evidence/final_metrics.json`** — machine-readable summary.
5. **`evidence/api/`** — final `/api/health`, `/api/exchanges`,
   `/api/reporting`, `/api/wallet` JSON captured before shutdown.
6. **`documents/`** — the moved governance and specification documents,
   including the full `CHANGELOG.md`.

## Headline result

| Measure | Result |
|---|---|
| Closed paper trades | 509 (482 scored) |
| Win / loss / scratch | 41 / 425 / 16 |
| Win rate | 8.51% |
| Net P&L | −81.533841 USDT |
| Return on 10,000 USDT trading capital | −0.816% |
| Return on total starting NAV | −0.383% |
| Profit factor | 0.110 |
| Positive days | 2 of 14 |

The system was paper-only. No real capital, private endpoint, API key or order
route was ever added.

## Final state

- Lifecycle: `POWER_OFF`, `shutdown_clean = 1`
- Open positions: 0
- Port 6262: free
- `com.sandwich.server` launchd job: unloaded
- Database: `data/sandwich.db`, integrity `ok`, WAL checkpointed
- Backup: `~/Dashboard/TradingBackups/Sandwich/Sandwich-backup-20261204-094812.zip`
  (SHA-256 `669bc571f405462104eed986a519a037f566ae09bd726aff59df9fe541fc90b4`)
- Test suite at closure: 453 passing (`make test`)
- Doctrine gates at closure: all passed, 19/19 protected hashes, 19/19 mirrors

## Note on repository checks

The root specifications were moved into `documents/` as part of the closure.
The frozen `docs/` mirrors and `protected.manifest.json` were left untouched, so
the pinned hashes remain verifiable. `make verify` was run and passed on the
tree before the move; the gate that reads root `ARCHITECTURE.md`,
`PROJECT_OVERVIEW.md` and `DATABASE_SCHEMA.md` needs those paths restored (or
the gate updated) if the project is ever revived.

## Reviving the project

Do not restart it expecting a different result. A revival needs a new
hypothesis, a new out-of-sample period, and a hard resume gate. See
`POSTMORTEM.md` §11 for the disposition and the minimum steps.
