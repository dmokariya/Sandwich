-- GENERATED FILE - DO NOT EDIT BY HAND.
-- Source: docs/DATABASE_SCHEMA.md §6.2 (universe widening, T-DOC-07)
-- Regenerate: python3 tools/ci/sync_schema.py
-- Verify:     python3 tools/ci/sync_schema.py --check
--
-- Owner amendment 2.0.0. Widens the four "underlying" CHECK constraints to
-- the Annex A register (BTC, ETH, SOL, XRP) and adds the SPOT instrument class
-- plus the venue quote currency by copy-and-rename. Every row is preserved;
-- indexes and triggers are recreated verbatim. app/db.py applies this migration
-- only when any register table still lacks the amendment tokens, and the whole
-- script runs in one transaction.

BEGIN IMMEDIATE;
DROP TABLE IF EXISTS instruments_003;
CREATE TABLE instruments_003 (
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
INSERT INTO instruments_003 (
    instrument_symbol, exchange, underlying, instrument_type,
    settlement_currency, quote_currency, base_currency, tick_size_micro_usdt,
    strike_price_micro_usdt, lot_size, min_order_size_units,
    quantity_precision, contract_multiplier, expiry_at, trading_status,
    paper_eligible, live_eligible, data_quality, is_active, synced_at,
    last_verified_at)
SELECT
    instrument_symbol, 'DELTA_INDIA', underlying, instrument_type,
    settlement_currency, 'USDT', underlying, tick_size_micro_usdt,
    strike_price_micro_usdt, lot_size, lot_size, 0, contract_multiplier,
    expiry_at, 'operational', 1, 0, 'VERIFIED', is_active, synced_at,
    synced_at
FROM instruments;
DROP TABLE instruments;
ALTER TABLE instruments_003 RENAME TO instruments;
CREATE INDEX IF NOT EXISTS idx_instruments_underlying ON instruments (underlying, expiry_at);
CREATE INDEX IF NOT EXISTS idx_instruments_exchange ON instruments (exchange, is_active);
CREATE INDEX IF NOT EXISTS idx_instruments_active ON instruments (is_active);

DROP TABLE IF EXISTS positions_003;
CREATE TABLE positions_003 (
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
INSERT INTO positions_003 (
    id, reference, trade_id, exchange, instrument_symbol, underlying,
    instrument_type, settlement_currency, strike_price_micro_usdt,
    contract_multiplier, lot_size, btc_quantity_satoshi, base_quantity_units,
    base_scale, status, quantity, entry_price_paise, exit_price_paise,
    entry_price_micro_usdt, exit_price_micro_usdt, premium_micro_usdt,
    fees_micro_usdt, funding_micro_usdt, pnl_micro_usdt, opened_at,
    closed_at, metadata_json)
SELECT
    id, reference, trade_id, 'DELTA_INDIA', instrument_symbol, underlying,
    instrument_type, settlement_currency, strike_price_micro_usdt,
    contract_multiplier, lot_size, btc_quantity_satoshi, btc_quantity_satoshi,
    100000000, status, quantity, entry_price_paise, exit_price_paise,
    entry_price_micro_usdt, exit_price_micro_usdt, premium_micro_usdt,
    fees_micro_usdt, funding_micro_usdt, pnl_micro_usdt, opened_at,
    closed_at, metadata_json
FROM positions;
DROP TABLE positions;
ALTER TABLE positions_003 RENAME TO positions;
CREATE INDEX IF NOT EXISTS idx_positions_status ON positions (status);
CREATE INDEX IF NOT EXISTS idx_positions_trade ON positions (trade_id);
CREATE INDEX IF NOT EXISTS idx_positions_instrument ON positions (instrument_symbol);
CREATE INDEX IF NOT EXISTS idx_positions_opened ON positions (opened_at);
CREATE TRIGGER IF NOT EXISTS trg_position_transition
BEFORE UPDATE OF status ON positions
WHEN NOT (
       (OLD.status = 'OPEN'              AND NEW.status IN ('PARTIALLY_CLOSED', 'CLOSED', 'MANUAL_CONTROL'))
    OR (OLD.status = 'PARTIALLY_CLOSED'  AND NEW.status IN ('PARTIALLY_CLOSED', 'CLOSED', 'MANUAL_CONTROL'))
    OR (OLD.status = 'MANUAL_CONTROL'    AND NEW.status IN ('MANUAL_CONTROL', 'CLOSED', 'OPEN'))
    OR  OLD.status = NEW.status )
BEGIN SELECT RAISE(ABORT, 'illegal position transition'); END;

DROP TABLE IF EXISTS market_candles_003;
CREATE TABLE market_candles_003 (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    instrument_symbol TEXT NOT NULL,
    exchange TEXT NOT NULL DEFAULT 'DELTA_INDIA',
    underlying TEXT NOT NULL,
    candle_open_at TEXT NOT NULL,
    open_micro_usdt INTEGER NOT NULL CHECK (open_micro_usdt > 0),
    high_micro_usdt INTEGER NOT NULL CHECK (high_micro_usdt > 0),
    low_micro_usdt INTEGER NOT NULL CHECK (low_micro_usdt > 0),
    close_micro_usdt INTEGER NOT NULL CHECK (close_micro_usdt > 0),
    volume_micro_usdt INTEGER NOT NULL DEFAULT 0 CHECK (volume_micro_usdt >= 0),
    bar_seconds INTEGER NOT NULL DEFAULT 300 CHECK (bar_seconds = 300),
    ingested_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    UNIQUE (instrument_symbol, candle_open_at),
    CHECK (high_micro_usdt >= open_micro_usdt),
    CHECK (high_micro_usdt >= close_micro_usdt),
    CHECK (low_micro_usdt <= open_micro_usdt),
    CHECK (low_micro_usdt <= close_micro_usdt)
);
INSERT INTO market_candles_003 (
    id, instrument_symbol, exchange, underlying, candle_open_at,
    open_micro_usdt, high_micro_usdt, low_micro_usdt, close_micro_usdt,
    volume_micro_usdt, bar_seconds, ingested_at)
SELECT
    id, instrument_symbol, 'DELTA_INDIA', underlying, candle_open_at,
    open_micro_usdt, high_micro_usdt, low_micro_usdt, close_micro_usdt,
    volume_micro_usdt, bar_seconds, ingested_at
FROM market_candles;
DROP TABLE market_candles;
ALTER TABLE market_candles_003 RENAME TO market_candles;
CREATE INDEX IF NOT EXISTS idx_candles_symbol_time
    ON market_candles (instrument_symbol, candle_open_at);
CREATE TRIGGER IF NOT EXISTS trg_candle_horizon
BEFORE INSERT ON market_candles
WHEN NEW.candle_open_at < strftime('%Y-%m-%dT%H:%M:%fZ', 'now', '-7 days')
BEGIN
    SELECT RAISE(ABORT, 'candle outside 7-day horizon');
END;
CREATE TRIGGER IF NOT EXISTS trg_candle_cap
AFTER INSERT ON market_candles
WHEN (SELECT COUNT(*) FROM market_candles
      WHERE instrument_symbol = NEW.instrument_symbol) > 2016
BEGIN
    DELETE FROM market_candles
    WHERE id IN (
        SELECT id FROM market_candles
        WHERE instrument_symbol = NEW.instrument_symbol
        ORDER BY candle_open_at ASC, id ASC
        LIMIT (
            SELECT COUNT(*) - 2016 FROM market_candles
            WHERE instrument_symbol = NEW.instrument_symbol
        )
    );
END;

DROP TABLE IF EXISTS orders_003;
CREATE TABLE orders_003 (
    order_id TEXT PRIMARY KEY,
    trade_id TEXT NOT NULL,
    exchange TEXT NOT NULL DEFAULT 'DELTA_INDIA',
    instrument_symbol TEXT NOT NULL,
    underlying TEXT NOT NULL,
    side TEXT NOT NULL CHECK (side IN ('BUY', 'SELL')),
    quantity INTEGER NOT NULL CHECK (quantity > 0),
    limit_price_micro_usdt INTEGER CHECK (limit_price_micro_usdt IS NULL OR limit_price_micro_usdt > 0),
    fill_price_micro_usdt INTEGER CHECK (fill_price_micro_usdt IS NULL OR fill_price_micro_usdt > 0),
    premium_micro_usdt INTEGER CHECK (premium_micro_usdt IS NULL OR premium_micro_usdt >= 0),
    status TEXT NOT NULL CHECK (status IN (
        'CREATED', 'ACCEPTED', 'PARTIALLY_FILLED', 'FILLED', 'CANCELLED', 'REJECTED')),
    cost_model_version TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
INSERT INTO orders_003 (
    order_id, trade_id, exchange, instrument_symbol, underlying, side,
    quantity, limit_price_micro_usdt, fill_price_micro_usdt,
    premium_micro_usdt, status, cost_model_version, created_at, updated_at)
SELECT
    order_id, trade_id, 'DELTA_INDIA', instrument_symbol, underlying, side,
    quantity, limit_price_micro_usdt, fill_price_micro_usdt,
    premium_micro_usdt, status, cost_model_version, created_at, updated_at
FROM orders;
DROP TABLE orders;
ALTER TABLE orders_003 RENAME TO orders;
CREATE INDEX IF NOT EXISTS idx_orders_trade ON orders (trade_id);
CREATE INDEX IF NOT EXISTS idx_orders_status ON orders (status);
COMMIT;
