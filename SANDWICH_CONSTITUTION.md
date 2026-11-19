# SANDWICH — CONSTITUTION

**Document ID:** `DOC-SW-CON-001`  
**Version:** `1.0.0`  
**Status:** `ACTIVE — SCAFFOLD`

This document is frozen. Its SHA-256 hash is pinned in
`protected.manifest.json`; boot fails closed if it drifts.

---

## ARTICLE 1 — LOCAL AND SINGLE-PORT

1.1 Sandwich binds exactly `127.0.0.1:6262`.

1.2 `APP_PORT` must equal `6262`. Any other value is a configuration error.

1.3 If 6262 is busy, Sandwich exits. It never selects another port and never
starts a second instance.

1.4 The HTTP surface is loopback only. No public listener, tunnel or proxy is
part of the application.

---

## ARTICLE 2 — PERSISTENCE

2.1 SQLite runs in WAL mode with `PRAGMA synchronous = FULL`.

2.2 Currency is stored only as integer atomic units in columns named `*_paise`.
Floating-point currency and `REAL` columns are prohibited.

2.3 Timestamps are ISO-8601 UTC strings.

2.4 The schema has one source of truth: `DATABASE_SCHEMA.md`. The migration file
is generated and verified, never hand-edited.

---

## ARTICLE 3 — POWERGATE

3.1 The only states are `POWER_OFF`, `POWER_ON`, `AUTOTRADER_RUNNING` and
`TAKE_BREAK`.

3.2 `POWER_OFF` is refused while any position has `status <> 'CLOSED'`. This
invariant is enforced in application logic and in a database trigger.

3.3 `POWER_OFF` is inert. The process owns no worker thread, timer, poller or
scheduled loop. The dashboard fetches only on load and on explicit action.

3.4 Every accepted transition is written to `constitutional_audit_log`.

---

## ARTICLE 4 — GOVERNANCE

4.1 Frozen documents are hash-pinned. Drift stops boot.

4.2 Root specifications and their `docs/` mirrors are byte-identical.

4.3 `make verify` and `make test` are the release gate. A change is not complete
until both pass.

4.4 Governance documents change only through an explicit owner amendment.

---

## ARTICLE 5 — SECRETS AND RECOVERY

5.1 `.env` values never appear in logs, commits, tracked files or backups.

5.2 Backups are atomic, SHA-256 checksummed zip archives written outside the
repository to `~/Dashboard/TradingBackups/Sandwich/`.

5.3 A backup is trusted only after snapshot verification passes.

---

## ARTICLE 6 — SCOPE

6.1 This repository is a scaffold. No domain execution logic, pricing formula,
broker integration or asset-specific rule is approved by this constitution.

6.2 Adding domain logic requires a separate, recorded owner decision.
