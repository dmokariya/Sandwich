# SANDWICH — CHANGELOG

All notable changes are recorded here. Dates are UTC.

---

## 2026-11-19 — 0.1.1-INIT — RESOLVED ARCHITECTURAL BASELINE

### Added

- Resolved venue, session and universe: NSE NIFTY 50 / BANKNIFTY / FINNIFTY,
  European cash-settled index options, read-only Kite data.
- Exact six-regime G0–G7 waterfall with the 160-bar warm-up and seven-day cap.
- Exact contract register for all twenty defined-risk strategies, with corrected
  regime eligibility, universal sizing and `L_max` bounds.
- Layer 4 Sentinel thresholds, the 50-trade hunting ceiling and the intraday
  14:45 / 15:15 / 15:30 lifecycle.
- Versioned Indian cost/friction engine with integer-paise rounding and
  once-only slippage.
- Logical ledger schema contract: `trades`, `positions`, `bucket_scores`,
  `audit_log`, plus supporting order/risk/score tables and atomic multi-leg
  commit boundaries. `DATABASE_SCHEMA.md` now records this as the Phase 2 target
  while the existing physical schema remains the sole DDL source.
- ADR-001 runtime/concurrency, ADR-002 telemetry, ADR-003 instrument-master
  synchronization, ADR-004 statutory cost engine; foundational decisions
  renumbered ADR-005–007 and residual discretion in ADR-008.

### Corrected

- Contradictory strategy “applicable/ineligible” regimes replaced by one
  eligibility set per strategy.
- Broken-wing fly normalized to the 1W / 2W structure consistent with its
  `L_max`.
- `STRAT-16` target corrected to 45% of maximum profit.
- Per-strategy lot hints replaced by the universal
  `floor(min(2% equity, ₹75,000) / L_max)` cap.
- The baseline port was normalized to `127.0.0.1:6262`.

### Governance

- `T-DOC-09` now forbids premature domain **implementation modules** while
  allowing the approved domain vocabulary in specifications.
- No runtime/application code was changed in this phase.
- Residual items are recorded in `OPEN_QUESTIONS.md`; none were defaulted.

---

## 2026-11-19 — 0.1.0-INIT — PHASE 1 INITIAL PAPERWORK

### Added

- `SANDWICH_CONSTITUTION.md` (`DOC-SW-CONST-001`, `1.0.0-DRAFT`): paper
  isolation, no-overfitting law, 7-calendar-day lookback cap, air-gapped risk
  priority, engine independence and invariant protection.
- `PROJECT_OVERVIEW.md` (`DOC-SW-OVERVIEW-001`): mission, runtime, resource
  footprint and PowerStation lifecycle contract.
- `ARCHITECTURE.md` (`DOC-SW-ARCH-001`): topology, four-tier state machine,
  break-disposition specification and database standard.
- `DECISIONS.md`: ADR-001 independent identity/port 6262, ADR-002 integer-only
  finance, ADR-003 terminal-position predicate, ADR-004 deferred mathematics.
- `OPEN_QUESTIONS.md`: five owner determinations blocking quantitative work.

### Governance

- All five Phase 1 documents mirrored byte-identically under `docs/`.
- `protected.manifest.json` re-pinned so the five documents — plus the existing
  agent rules and schema — fail boot on hash drift.
- Quantitative scope explicitly labelled `PENDING OWNER SPECIFICATION &
  ARCHITECTURAL FREEZE`; no formula, threshold, fee rate or regime rule was
  introduced.
- No runtime/application code was changed or generated in this phase.

### Verification

- `make verify`: all doctrine gates pass, including `T-DOC-03`
  paper-isolation/no-overfitting token scan.
- `make test`: 63 tests pass.
- No live order path, order-matching loop, backtest engine or unapproved
  mathematical formula exists in the repository.

---

## 2026-11-19 — 0.1.0 — ARCHITECTURAL SCAFFOLD

### Added

- Independent repository skeleton for Sandwich.
- Loopback server bound strictly to `127.0.0.1:6262`; `APP_PORT` other than
  `6262` is refused and a busy port is a hard exit.
- PowerGate state machine with `POWER_OFF`, `POWER_ON`, `AUTOTRADER_RUNNING`
  and `TAKE_BREAK`, including the active-position guard and transition audit.
- SQLite harness with WAL, `synchronous = FULL`, integer `*_paise` currency
  convention, ISO-8601 UTC timestamps and a generated migration.
- Protected-document manifest with SHA-256 pinning and fail-closed boot.
- Root/`docs` byte-identical mirror tooling.
- Credential redaction filter and tracked-file secret scan.
- Atomic SHA-256 checksummed backup, restore and prune pipeline targeting
  `~/Dashboard/TradingBackups/Sandwich/`, with `SHA256SUMS`, a runnable
  `scripts/backup.sh`, `BACKUP.md`, and 10-newest-plus-monthly retention.
- `make verify`, `make test`, `make schema`, `make docs`, `make pin`,
  `make run`, `make backup`, `make smoke`.
- Unit, doctrine and integration test suites.

### Excluded by design

- Domain execution logic, pricing formulas, broker transports, instrument
  masters, options-chain handling, statutory cost schedules and any strategy
  registry.
- Historical databases, local runtime data and prior commit history.

### Notes

- The release gate for this scaffold is `make verify && make test` with the
  integration smoke test running against port 6262.
