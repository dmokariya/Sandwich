# SANDWICH — CHANGELOG

All notable changes are recorded here. Dates are UTC.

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
