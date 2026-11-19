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
    session_epoch_started_at TEXT,
    last_settlement_at TEXT,
    last_funding_at TEXT,
    last_boot_at TEXT,
    last_shutdown_at TEXT,
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE TABLE IF NOT EXISTS instruments (
    instrument_symbol TEXT PRIMARY KEY, -- dynamic_universe_v3
    exchange TEXT NOT NULL DEFAULT 'DELTA_INDIA',
    underlying TEXT NOT NULL,
    instrument_type TEXT NOT NULL CHECK (instrument_type IN ('CALL', 'PUT', 'PERP', 'FUTURE', 'SPOT')),
    settlement_currency TEXT NOT NULL CHECK (settlement_currency IN ('USDT', 'USD', 'INR')),
    quote_currency TEXT NOT NULL DEFAULT 'USDT' CHECK (quote_currency IN ('USDT', 'USD', 'INR')),
    base_currency TEXT NOT NULL DEFAULT '',
    tick_size_micro_usdt INTEGER NOT NULL CHECK (tick_size_micro_usdt > 0),
    strike_price_micro_usdt INTEGER,
    lot_size INTEGER NOT NULL CHECK (lot_size > 0),
    min_order_size_units INTEGER NOT NULL DEFAULT 1 CHECK (min_order_size_units >= 0),
    quantity_precision INTEGER NOT NULL DEFAULT 0 CHECK (quantity_precision >= 0),
    contract_multiplier INTEGER NOT NULL CHECK (contract_multiplier > 0),
    expiry_at TEXT,
    trading_status TEXT NOT NULL DEFAULT 'operational',
    paper_eligible INTEGER NOT NULL DEFAULT 1 CHECK (paper_eligible IN (0, 1)),
    live_eligible INTEGER NOT NULL DEFAULT 0 CHECK (live_eligible IN (0, 1)),
    data_quality TEXT NOT NULL DEFAULT 'VERIFIED',
    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    synced_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    last_verified_at TEXT,
    CHECK (
        (instrument_type IN ('PERP', 'SPOT') AND expiry_at IS NULL AND strike_price_micro_usdt IS NULL)
        OR (instrument_type = 'FUTURE' AND expiry_at IS NOT NULL AND strike_price_micro_usdt IS NULL)
        OR (instrument_type IN ('CALL', 'PUT') AND expiry_at IS NOT NULL AND strike_price_micro_usdt IS NOT NULL)
    )
);
CREATE INDEX IF NOT EXISTS idx_instruments_underlying ON instruments (underlying, expiry_at);
CREATE INDEX IF NOT EXISTS idx_instruments_active ON instruments (is_active);

CREATE TABLE IF NOT EXISTS positions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    reference TEXT NOT NULL UNIQUE,
    trade_id TEXT,
    exchange TEXT NOT NULL DEFAULT 'DELTA_INDIA',
    instrument_symbol TEXT,
    underlying TEXT,
    instrument_type TEXT CHECK (instrument_type IS NULL OR instrument_type IN ('CALL', 'PUT', 'PERP', 'FUTURE', 'SPOT')),
    settlement_currency TEXT CHECK (settlement_currency IS NULL OR settlement_currency IN ('USDT', 'USD', 'INR')),
    strike_price_micro_usdt INTEGER,
    contract_multiplier INTEGER CHECK (contract_multiplier IS NULL OR contract_multiplier > 0),
    lot_size INTEGER CHECK (lot_size IS NULL OR lot_size > 0),
    btc_quantity_satoshi INTEGER CHECK (btc_quantity_satoshi IS NULL OR btc_quantity_satoshi >= 0),
    base_quantity_units INTEGER CHECK (base_quantity_units IS NULL OR base_quantity_units >= 0),
    base_scale INTEGER CHECK (base_scale IS NULL OR base_scale > 0),
    status TEXT NOT NULL CHECK (status IN ('OPEN', 'PARTIALLY_CLOSED', 'CLOSED', 'MANUAL_CONTROL')),
    quantity INTEGER NOT NULL DEFAULT 0 CHECK (quantity >= 0),
    entry_price_paise INTEGER,
    exit_price_paise INTEGER,
    entry_price_micro_usdt INTEGER,
    exit_price_micro_usdt INTEGER,
    premium_micro_usdt INTEGER,
    fees_micro_usdt INTEGER,
    funding_micro_usdt INTEGER,
    pnl_micro_usdt INTEGER,
    opened_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    closed_at TEXT,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    CHECK ((status = 'CLOSED') = (closed_at IS NOT NULL)),
    CHECK (settlement_currency <> 'USDT' OR (entry_price_paise IS NULL AND exit_price_paise IS NULL)),
    CHECK (settlement_currency <> 'INR' OR (entry_price_micro_usdt IS NULL AND exit_price_micro_usdt IS NULL))
);
CREATE INDEX IF NOT EXISTS idx_positions_status ON positions (status);
CREATE INDEX IF NOT EXISTS idx_positions_trade ON positions (trade_id);
CREATE INDEX IF NOT EXISTS idx_positions_instrument ON positions (instrument_symbol);
CREATE INDEX IF NOT EXISTS idx_positions_opened ON positions (opened_at);

CREATE TABLE IF NOT EXISTS ledger_entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    entry_type TEXT NOT NULL,
    currency TEXT NOT NULL DEFAULT 'INR' CHECK (currency IN ('USDT', 'INR')),
    amount_paise INTEGER,
    balance_after_paise INTEGER,
    amount_micro_usdt INTEGER,
    balance_after_micro_usdt INTEGER,
    description TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    CHECK (
        (currency = 'INR' AND amount_paise IS NOT NULL AND balance_after_paise IS NOT NULL
         AND amount_micro_usdt IS NULL AND balance_after_micro_usdt IS NULL)
        OR
        (currency = 'USDT' AND amount_micro_usdt IS NOT NULL AND balance_after_micro_usdt IS NOT NULL
         AND amount_paise IS NULL AND balance_after_paise IS NULL)
    )
);
CREATE INDEX IF NOT EXISTS idx_ledger_created ON ledger_entries (created_at);

CREATE TABLE IF NOT EXISTS funding_rates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    instrument_symbol TEXT NOT NULL,
    funding_at TEXT NOT NULL,
    funding_rate_e8 INTEGER NOT NULL,
    mark_price_micro_usdt INTEGER,
    index_price_micro_usdt INTEGER,
    recorded_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    UNIQUE (instrument_symbol, funding_at),
    CHECK (mark_price_micro_usdt IS NULL OR mark_price_micro_usdt > 0),
    CHECK (index_price_micro_usdt IS NULL OR index_price_micro_usdt > 0)
);
CREATE INDEX IF NOT EXISTS idx_funding_at ON funding_rates (funding_at);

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
