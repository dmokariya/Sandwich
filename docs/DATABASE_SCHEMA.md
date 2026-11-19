# SANDWICH — DATABASE SCHEMA

**Document ID:** `DOC-SW-DB-001`  
**Version:** `1.0.0`  
**Status:** `ACTIVE — SCAFFOLD`

This document owns the canonical DDL. `db/migrations/001_schema.sql` is generated
from the block below by `tools/ci/sync_schema.py`; a hand edit to the migration is
a defect and `make verify` fails.

---

## 1. PERSISTENCE CONTRACT

1. SQLite in WAL mode (`PRAGMA journal_mode = WAL`).
2. Full synchronous durability (`PRAGMA synchronous = FULL`).
3. Currency is stored only as integer atomic units in columns named `*_paise`.
   Floating-point currency is prohibited. There are no `REAL` columns.
4. Timestamps are ISO-8601 UTC strings, produced by
   `strftime('%Y-%m-%dT%H:%M:%fZ', 'now')` or `app.state.now_iso()`.
5. The migration file is generated; the document is the single source of truth.

---

## 2. TABLES

| Table | Purpose |
|---|---|
| `system_state` | One row. Holds the current PowerGate state and boot/shutdown markers. |
| `positions` | Generic active-position register used by the `POWER_OFF` invariant. |
| `ledger_entries` | Append-only integer-currency ledger demonstrating the `*_paise` convention. |
| `constitutional_audit_log` | Append-only governance audit trail. |
| `system_logs` | Operational log sink. |
| `backups` | Verified SHA-256 backup register. |

The schema contains no trading, instrument, strategy, exchange or statutory-cost
objects. Those are deliberately out of scope for the scaffold.

---

## 3. FULL DDL

```sql
CREATE TABLE IF NOT EXISTS system_state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    app_power_state TEXT NOT NULL CHECK (app_power_state IN ('POWER_OFF', 'POWER_ON', 'AUTOTRADER_RUNNING', 'TAKE_BREAK')),
    shutdown_clean INTEGER NOT NULL DEFAULT 0 CHECK (shutdown_clean IN (0, 1)),
    last_boot_at TEXT,
    last_shutdown_at TEXT,
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE TABLE IF NOT EXISTS positions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    reference TEXT NOT NULL UNIQUE,
    status TEXT NOT NULL CHECK (status IN ('OPEN', 'PARTIALLY_CLOSED', 'CLOSED', 'MANUAL_CONTROL')),
    quantity INTEGER NOT NULL DEFAULT 0 CHECK (quantity >= 0),
    entry_price_paise INTEGER,
    exit_price_paise INTEGER,
    opened_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    closed_at TEXT,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    CHECK ((status = 'CLOSED') = (closed_at IS NOT NULL))
);
CREATE INDEX IF NOT EXISTS idx_positions_status ON positions (status);
CREATE INDEX IF NOT EXISTS idx_positions_opened ON positions (opened_at);

CREATE TABLE IF NOT EXISTS ledger_entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    entry_type TEXT NOT NULL,
    amount_paise INTEGER NOT NULL,
    balance_after_paise INTEGER NOT NULL,
    description TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX IF NOT EXISTS idx_ledger_created ON ledger_entries (created_at);

CREATE TABLE IF NOT EXISTS constitutional_audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rule_id TEXT NOT NULL,
    check_name TEXT NOT NULL,
    evaluation_result TEXT NOT NULL CHECK (evaluation_result IN ('PASS', 'FAIL', 'VIOLATION_BLOCKED')),
    details TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX IF NOT EXISTS idx_audit_created ON constitutional_audit_log (created_at);

CREATE TABLE IF NOT EXISTS system_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    level TEXT NOT NULL CHECK (level IN ('DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL')),
    subsystem TEXT NOT NULL,
    message TEXT NOT NULL,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX IF NOT EXISTS idx_logs_created ON system_logs (created_at);

CREATE TABLE IF NOT EXISTS backups (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    file_path TEXT NOT NULL UNIQUE,
    file_size_bytes INTEGER NOT NULL,
    checksum_sha256 TEXT NOT NULL,
    verification_status TEXT NOT NULL CHECK (verification_status IN ('VERIFIED_OK', 'FAILED')),
    restoration_test_result TEXT NOT NULL CHECK (restoration_test_result IN ('PASS', 'FAIL')),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE TRIGGER IF NOT EXISTS trg_power_off_guard
BEFORE UPDATE OF app_power_state ON system_state
WHEN NEW.app_power_state = 'POWER_OFF'
 AND EXISTS (SELECT 1 FROM positions WHERE status <> 'CLOSED')
BEGIN SELECT RAISE(ABORT, 'POWER_OFF blocked: active positions remain'); END;

CREATE TRIGGER IF NOT EXISTS trg_position_transition
BEFORE UPDATE OF status ON positions
WHEN NOT (
       (OLD.status = 'OPEN'              AND NEW.status IN ('PARTIALLY_CLOSED', 'CLOSED', 'MANUAL_CONTROL'))
    OR (OLD.status = 'PARTIALLY_CLOSED'  AND NEW.status IN ('PARTIALLY_CLOSED', 'CLOSED', 'MANUAL_CONTROL'))
    OR (OLD.status = 'MANUAL_CONTROL'    AND NEW.status IN ('MANUAL_CONTROL', 'CLOSED', 'OPEN'))
    OR  OLD.status = NEW.status )
BEGIN SELECT RAISE(ABORT, 'illegal position transition'); END;

CREATE TRIGGER IF NOT EXISTS trg_audit_append_only_update
BEFORE UPDATE ON constitutional_audit_log
BEGIN SELECT RAISE(ABORT, 'constitutional_audit_log is append-only'); END;

CREATE TRIGGER IF NOT EXISTS trg_audit_append_only_delete
BEFORE DELETE ON constitutional_audit_log
BEGIN SELECT RAISE(ABORT, 'constitutional_audit_log is append-only'); END;

CREATE TRIGGER IF NOT EXISTS trg_ledger_append_only_update
BEFORE UPDATE ON ledger_entries
BEGIN SELECT RAISE(ABORT, 'ledger_entries is append-only'); END;

CREATE TRIGGER IF NOT EXISTS trg_ledger_append_only_delete
BEFORE DELETE ON ledger_entries
BEGIN SELECT RAISE(ABORT, 'ledger_entries is append-only'); END;
```

---

## 4. INVARIANTS

- `trg_power_off_guard` makes the `POWER_OFF` invariant impossible to bypass,
  even with direct SQL.
- Audit and ledger tables reject `UPDATE` and `DELETE`.
- A position may only be `CLOSED` when `closed_at` is set.
- The schema is seeded with exactly one `system_state` row in `POWER_OFF`.

---

## 5. MIGRATION

```bash
make schema   # regenerate db/migrations/001_schema.sql from this document
make verify   # fail if the migration is stale
```

---

## 6. TARGET PHASE 2 LEDGER CONTRACT (LOGICAL)

`ARCHITECTURE.md` §6 defines the target core ledger: `trades`, `positions`,
`bucket_scores` and `audit_log`, plus the supporting `orders`, `score_events`,
`risk_events`, `ledger_entries`, `instruments`, `market_regime_history`,
`system_state`, `system_logs` and `backups` tables.

That contract is logical only. The Phase 1 physical schema above remains the sole
DDL source until a reviewed replacement migration is produced. No second DDL
document, hand-written migration or parallel ledger may be introduced.
