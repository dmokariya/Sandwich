-- GENERATED FILE - DO NOT EDIT BY HAND.
-- Source: docs/DATABASE_SCHEMA.md §6.5 (quote-currency widening, T-DOC-07)
-- Regenerate: python3 tools/ci/sync_schema.py
-- Verify:     python3 tools/ci/sync_schema.py --check

BEGIN IMMEDIATE;
DROP TABLE IF EXISTS instruments_006;
CREATE TABLE instruments_006 (
    instrument_symbol TEXT PRIMARY KEY, -- dynamic_universe_v3
    exchange TEXT NOT NULL DEFAULT 'DELTA_INDIA',
    underlying TEXT NOT NULL,
    instrument_type TEXT NOT NULL CHECK (instrument_type IN ('CALL', 'PUT', 'PERP', 'FUTURE', 'SPOT')),
    settlement_currency TEXT NOT NULL CHECK (settlement_currency IN ('USDT', 'USD', 'INR')),
    quote_currency TEXT NOT NULL DEFAULT 'USDT' CHECK (quote_currency IN ('USDT', 'USD', 'USDC', 'FDUSD', 'INR')),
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
INSERT INTO instruments_006 SELECT * FROM instruments;
DROP TABLE instruments;
ALTER TABLE instruments_006 RENAME TO instruments;
CREATE INDEX IF NOT EXISTS idx_instruments_underlying ON instruments (underlying, expiry_at);
CREATE INDEX IF NOT EXISTS idx_instruments_exchange ON instruments (exchange, is_active);
CREATE INDEX IF NOT EXISTS idx_instruments_active ON instruments (is_active);

DROP TABLE IF EXISTS instrument_capabilities_006;
CREATE TABLE instrument_capabilities_006 (
    instrument_symbol TEXT PRIMARY KEY,
    instrument_class TEXT NOT NULL CHECK (instrument_class IN ('OPTION', 'PERP', 'FUTURE', 'SPOT')),
    exchange TEXT NOT NULL DEFAULT 'DELTA_INDIA',
    underlying TEXT NOT NULL,
    quote_currency TEXT NOT NULL DEFAULT 'USDT' CHECK (quote_currency IN ('USDT', 'USD', 'USDC', 'FDUSD', 'INR')),
    status TEXT NOT NULL,
    liquidity_verified INTEGER NOT NULL DEFAULT 0 CHECK (liquidity_verified IN (0, 1)),
    note TEXT NOT NULL DEFAULT '',
    captured_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
INSERT INTO instrument_capabilities_006 SELECT * FROM instrument_capabilities;
DROP TABLE instrument_capabilities;
ALTER TABLE instrument_capabilities_006 RENAME TO instrument_capabilities;
COMMIT;
