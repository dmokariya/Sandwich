-- GENERATED FILE - DO NOT EDIT BY HAND.
-- Source: docs/DATABASE_SCHEMA.md §6.3 (engine expansion, T-DOC-07)
-- Regenerate: python3 tools/ci/sync_schema.py
-- Verify:     python3 tools/ci/sync_schema.py --check
--
-- Owner amendment 2.0.0. Additive tables for directional assessments, signal
-- idempotency, the rejection funnel, automatic exits, funding, bucket events
-- and the venue capability matrix. No existing object is altered.

CREATE TABLE IF NOT EXISTS signal_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    signal_key TEXT NOT NULL UNIQUE,
    strategy_id TEXT NOT NULL,
    underlying TEXT NOT NULL CHECK (underlying IN ('BTC', 'ETH', 'SOL', 'XRP')),
    candle_open_at TEXT NOT NULL DEFAULT '',
    direction TEXT NOT NULL DEFAULT '',
    trade_id TEXT NOT NULL,
    instrument_class TEXT NOT NULL CHECK (instrument_class IN ('OPTION', 'PERP', 'SPOT')),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX IF NOT EXISTS idx_signal_events_trade ON signal_events (trade_id);
CREATE INDEX IF NOT EXISTS idx_signal_events_created ON signal_events (created_at);

CREATE TABLE IF NOT EXISTS market_assessments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    instrument_symbol TEXT NOT NULL,
    underlying TEXT NOT NULL CHECK (underlying IN ('BTC', 'ETH', 'SOL', 'XRP')),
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
CREATE INDEX IF NOT EXISTS idx_assessments_underlying
    ON market_assessments (underlying, candle_open_at);

CREATE TABLE IF NOT EXISTS pipeline_funnel (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ist_date TEXT NOT NULL,
    stage TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    count INTEGER NOT NULL DEFAULT 0 CHECK (count >= 0),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    UNIQUE (ist_date, stage, reason)
);
CREATE INDEX IF NOT EXISTS idx_funnel_date ON pipeline_funnel (ist_date);

CREATE TABLE IF NOT EXISTS exit_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trade_id TEXT NOT NULL,
    exit_reason TEXT NOT NULL,
    exit_price_micro_usdt INTEGER CHECK (exit_price_micro_usdt IS NULL OR exit_price_micro_usdt > 0),
    net_pnl_micro_usdt INTEGER NOT NULL DEFAULT 0,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX IF NOT EXISTS idx_exit_events_trade ON exit_events (trade_id);
CREATE INDEX IF NOT EXISTS idx_exit_events_created ON exit_events (created_at);

CREATE TABLE IF NOT EXISTS funding_payments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trade_id TEXT NOT NULL,
    instrument_symbol TEXT NOT NULL,
    funding_at TEXT NOT NULL,
    funding_rate_e8 INTEGER NOT NULL,
    amount_micro_usdt INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    UNIQUE (trade_id, funding_at)
);
CREATE INDEX IF NOT EXISTS idx_funding_payments_trade ON funding_payments (trade_id);

CREATE TABLE IF NOT EXISTS bucket_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trade_id TEXT NOT NULL,
    strategy_id TEXT NOT NULL,
    regime_id TEXT NOT NULL,
    event_type TEXT NOT NULL CHECK (event_type IN ('PROMOTION', 'DEMOTION')),
    experience_after INTEGER NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX IF NOT EXISTS idx_bucket_events_bucket
    ON bucket_events (strategy_id, regime_id);

CREATE TABLE IF NOT EXISTS instrument_capabilities (
    instrument_symbol TEXT PRIMARY KEY,
    instrument_class TEXT NOT NULL CHECK (instrument_class IN ('OPTION', 'PERP', 'SPOT')),
    underlying TEXT NOT NULL CHECK (underlying IN ('BTC', 'ETH', 'SOL', 'XRP')),
    quote_currency TEXT NOT NULL DEFAULT 'USDT' CHECK (quote_currency IN ('USDT', 'INR')),
    status TEXT NOT NULL,
    liquidity_verified INTEGER NOT NULL DEFAULT 0 CHECK (liquidity_verified IN (0, 1)),
    note TEXT NOT NULL DEFAULT '',
    captured_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE TRIGGER IF NOT EXISTS trg_signal_events_no_update
BEFORE UPDATE ON signal_events
BEGIN SELECT RAISE(ABORT, 'signal_events is append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_signal_events_no_delete
BEFORE DELETE ON signal_events
BEGIN SELECT RAISE(ABORT, 'signal_events is append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_assessments_no_update
BEFORE UPDATE ON market_assessments
BEGIN SELECT RAISE(ABORT, 'market_assessments is append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_assessments_no_delete
BEFORE DELETE ON market_assessments
BEGIN SELECT RAISE(ABORT, 'market_assessments is append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_exit_events_no_update
BEFORE UPDATE ON exit_events
BEGIN SELECT RAISE(ABORT, 'exit_events is append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_exit_events_no_delete
BEFORE DELETE ON exit_events
BEGIN SELECT RAISE(ABORT, 'exit_events is append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_funding_payments_no_update
BEFORE UPDATE ON funding_payments
BEGIN SELECT RAISE(ABORT, 'funding_payments is append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_funding_payments_no_delete
BEFORE DELETE ON funding_payments
BEGIN SELECT RAISE(ABORT, 'funding_payments is append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_bucket_events_no_update
BEFORE UPDATE ON bucket_events
BEGIN SELECT RAISE(ABORT, 'bucket_events is append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_bucket_events_no_delete
BEFORE DELETE ON bucket_events
BEGIN SELECT RAISE(ABORT, 'bucket_events is append-only'); END;
