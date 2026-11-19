-- GENERATED FILE - DO NOT EDIT BY HAND.
-- Source: docs/DATABASE_SCHEMA.md §6.4 (multi-asset widening, T-DOC-07)
-- Regenerate: python3 tools/ci/sync_schema.py
-- Verify:     python3 tools/ci/sync_schema.py --check
--
-- Amendment 3.0.0. Rebuilds the three append-only event tables whose old
-- underlying CHECK was limited to four assets. Every row is preserved.

BEGIN IMMEDIATE;
DROP TABLE IF EXISTS signal_events_005;
CREATE TABLE signal_events_005 (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    signal_key TEXT NOT NULL UNIQUE,
    strategy_id TEXT NOT NULL,
    exchange TEXT NOT NULL DEFAULT 'DELTA_INDIA',
    underlying TEXT NOT NULL,
    candle_open_at TEXT NOT NULL DEFAULT '',
    direction TEXT NOT NULL DEFAULT '',
    trade_id TEXT NOT NULL,
    instrument_class TEXT NOT NULL CHECK (instrument_class IN ('OPTION', 'PERP', 'FUTURE', 'SPOT')),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
INSERT INTO signal_events_005 (
    id, signal_key, strategy_id, exchange, underlying, candle_open_at,
    direction, trade_id, instrument_class, created_at)
SELECT id, signal_key, strategy_id, 'DELTA_INDIA', underlying,
    candle_open_at, direction, trade_id, instrument_class, created_at
FROM signal_events;
DROP TABLE signal_events;
ALTER TABLE signal_events_005 RENAME TO signal_events;
CREATE INDEX IF NOT EXISTS idx_signal_events_trade ON signal_events (trade_id);
CREATE INDEX IF NOT EXISTS idx_signal_events_created ON signal_events (created_at);
CREATE TRIGGER IF NOT EXISTS trg_signal_events_no_update
BEFORE UPDATE ON signal_events
BEGIN SELECT RAISE(ABORT, 'signal_events is append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_signal_events_no_delete
BEFORE DELETE ON signal_events
BEGIN SELECT RAISE(ABORT, 'signal_events is append-only'); END;

DROP TABLE IF EXISTS market_assessments_005;
CREATE TABLE market_assessments_005 (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    instrument_symbol TEXT NOT NULL,
    exchange TEXT NOT NULL DEFAULT 'DELTA_INDIA',
    underlying TEXT NOT NULL,
    candle_open_at TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN (
        'BULLISH', 'BEARISH', 'NEUTRAL', 'RANGE', 'HIGH_VOLATILITY',
        'INSUFFICIENT_DATA')),
    confidence INTEGER NOT NULL CHECK (confidence BETWEEN 0 AND 100),
    score INTEGER NOT NULL CHECK (score BETWEEN -100 AND 100),
    observations_json TEXT NOT NULL DEFAULT '[]',
    indicators_json TEXT NOT NULL DEFAULT '{}',
    higher_timeframe_json TEXT NOT NULL DEFAULT '{}',
    bars INTEGER NOT NULL DEFAULT 0 CHECK (bars >= 0),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    UNIQUE (instrument_symbol, candle_open_at)
);
INSERT INTO market_assessments_005 (
    id, instrument_symbol, exchange, underlying, candle_open_at, state,
    confidence, score, observations_json, indicators_json,
    higher_timeframe_json, bars, created_at)
SELECT id, instrument_symbol, 'DELTA_INDIA', underlying, candle_open_at,
    state, confidence, score, observations_json, indicators_json,
    higher_timeframe_json, bars, created_at
FROM market_assessments;
DROP TABLE market_assessments;
ALTER TABLE market_assessments_005 RENAME TO market_assessments;
CREATE INDEX IF NOT EXISTS idx_assessments_underlying
    ON market_assessments (underlying, candle_open_at);
CREATE INDEX IF NOT EXISTS idx_assessments_exchange
    ON market_assessments (exchange, candle_open_at);
CREATE TRIGGER IF NOT EXISTS trg_assessments_no_update
BEFORE UPDATE ON market_assessments
BEGIN SELECT RAISE(ABORT, 'market_assessments is append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_assessments_no_delete
BEFORE DELETE ON market_assessments
BEGIN SELECT RAISE(ABORT, 'market_assessments is append-only'); END;

DROP TABLE IF EXISTS instrument_capabilities_005;
CREATE TABLE instrument_capabilities_005 (
    instrument_symbol TEXT PRIMARY KEY,
    instrument_class TEXT NOT NULL CHECK (instrument_class IN ('OPTION', 'PERP', 'FUTURE', 'SPOT')),
    exchange TEXT NOT NULL DEFAULT 'DELTA_INDIA',
    underlying TEXT NOT NULL,
    quote_currency TEXT NOT NULL DEFAULT 'USDT' CHECK (quote_currency IN ('USDT', 'USD', 'INR')),
    status TEXT NOT NULL,
    liquidity_verified INTEGER NOT NULL DEFAULT 0 CHECK (liquidity_verified IN (0, 1)),
    note TEXT NOT NULL DEFAULT '',
    captured_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
INSERT INTO instrument_capabilities_005 (
    instrument_symbol, instrument_class, exchange, underlying, quote_currency,
    status, liquidity_verified, note, captured_at)
SELECT instrument_symbol, instrument_class, 'DELTA_INDIA', underlying,
    quote_currency, status, liquidity_verified, note, captured_at
FROM instrument_capabilities;
DROP TABLE instrument_capabilities;
ALTER TABLE instrument_capabilities_005 RENAME TO instrument_capabilities;
COMMIT;
