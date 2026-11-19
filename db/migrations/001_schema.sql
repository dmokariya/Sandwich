-- GENERATED FILE - DO NOT EDIT BY HAND.
-- Source: docs/DATABASE_SCHEMA.md (single canonical DDL, T-DOC-07)
-- Regenerate: python3 tools/ci/sync_schema.py
-- Verify:     python3 tools/ci/sync_schema.py --check
--
-- The canonical document is the authority. A hand edit here is a defect and the
-- CI gate fails on the next run.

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
