# SANDWICH — CHANGELOG

All notable changes are recorded here. Dates are UTC.

---

## 2026-11-19 — 0.2.0-INIT — DELTA INDIA CRYPTO PIVOT

### Changed

- Domain pivoted exclusively to **Delta Exchange India** crypto derivatives:
  BTC and ETH options plus BTC/ETH perpetual futures for reference/hedge.
- Public read-only REST and WebSocket endpoints pinned:
  `https://api.india.delta.exchange` and
  `wss://socket.india.delta.exchange`.
- Private execution, order, deposit, withdrawal and trading-credential surfaces
  are hard-blocked.
- Session model replaced with continuous 24/7 operation: synthetic accounting
  epoch at 00:00 UTC, contract settlement at 08:00 UTC, funding at 00:00,
  08:00 and 16:00 UTC. Multi-day holds are permitted; options settle at expiry.
- Memory ceiling recalculated to 2,016 five-minute bars over seven calendar days;
  warm-up remains 160 bars.
- Integer accounting expanded to paise (INR), micro-USDT (USDT, 10^6) and
  satoshi (BTC base quantity, 10^8).
- Risk sentinel adapted with a 5% daily-epoch loss cap, 10% trailing drawdown,
  80% margin utilisation, position limits, net-delta and tail-risk caps, plus a
  mark/index divergence guard and funding accrual.
- Fee engine replaced with versioned Delta maker/taker fees, 18% GST, 1% TDS
  where applicable, 30% VDA reporting, funding and L2 depth-aware slippage.
- The twenty bounded option structures are mapped to BTC/ETH contracts with `W`
  sourced from instrument metadata and universal atomic-unit sizing.

### Schema

- `instruments` added for BTC/ETH calls, puts and perpetuals.
- `funding_rates` added for 8-hour funding cycles.
- `positions` extended with crypto symbols, underlying, settlement currency,
  strike, multiplier, lot, satoshi quantity and micro-USDT values.
- `ledger_entries` now supports USDT and INR rows with mutually exclusive scales.
- `system_state` records epoch, settlement and funding timestamps.
- `trg_power_off_guard` and all fail-closed constraints preserved.
- `DATABASE_SCHEMA.md` regenerated into `db/migrations/001_schema.sql`.

### Governance

- `T-DOC-03` now blocks private execution, deposit, withdrawal and credential
  tokens in code.
- `T-DOC-08` now scrubs the legacy venue vocabulary in addition to source
  identity and the legacy port.
- `T-DOC-09` blocks premature crypto implementation modules.
- `T-DOC-12` pins the Delta India public REST/WebSocket endpoints.
- No live trading code, strategy implementation, ingestion worker or execution
  engine was added.

### Verification

- `make verify`: all doctrine gates pass.
- `make test`: passes.
- Backup archive recorded in `~/Dashboard/TradingBackups/Sandwich/`.

---

## 2026-11-19 — 0.1.1-INIT — PRIOR RESOLVED BASELINE (SUPERSEDED)

### Note

The earlier quantitative baseline was withdrawn by the crypto pivot. Its venue,
session, contract widths and statutory schedule are no longer part of Sandwich.
The retained pieces are the governance invariants, PowerGate, integer-accounting
principle, forward-only learning and checksummed backup pipeline.

### Retained

- Protected-document hashes and byte-identical mirrors.
- Fixed local port 6262 and fail-closed bind policy.
- `POWER_OFF` terminal-position guard.
- 20 × 6 isolated scoring matrix and +10/−5 experience mechanics.
- No-backtesting and seven-calendar-day memory laws.

---

## 2026-11-19 — 0.1.0-INIT — INITIAL GOVERNANCE SUITE

- Constitution, project overview, architecture, ADR register and open questions.
- Mirror protocol and SHA-256 protected manifest.
- CI gates for paper isolation, mirrors, schema sync, identity scrub, zero
  background work, port pin and secret leakage.
- No runtime/application code was generated in this phase.

---

## 2026-11-19 — 0.0.1 — ARCHITECTURAL SCAFFOLD

- Independent repository and fresh root commit.
- Loopback server bound strictly to `127.0.0.1:6262`.
- Four-tier PowerGate with `POWER_OFF`, `POWER_ON`, `AUTOTRADER_RUNNING` and
  `TAKE_BREAK`, including the active-position guard and transition audit.
- SQLite harness with WAL, `synchronous = FULL`, integer atomic-unit accounting,
  ISO-8601 UTC timestamps and generated migration.
- Protected manifest, root/docs mirror tooling, credential redaction and
  checksummed backup/restore/prune with `SHA256SUMS`.
- Unit, doctrine and integration test suites.

---

## Release Gate

`make verify && make test`, with the integration smoke test running against port
6262. Backups are one checksummed zip per run in
`~/Dashboard/TradingBackups/Sandwich/`.
