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
    exchange TEXT NOT NULL DEFAULT 'DELTA_INDIA',
    underlying TEXT NOT NULL,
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
    instrument_class TEXT NOT NULL CHECK (instrument_class IN ('OPTION', 'PERP', 'FUTURE', 'SPOT')),
    exchange TEXT NOT NULL DEFAULT 'DELTA_INDIA',
    underlying TEXT NOT NULL,
    quote_currency TEXT NOT NULL DEFAULT 'USDT' CHECK (quote_currency IN ('USDT', 'INR')),
    status TEXT NOT NULL,
    liquidity_verified INTEGER NOT NULL DEFAULT 0 CHECK (liquidity_verified IN (0, 1)),
    note TEXT NOT NULL DEFAULT '',
    captured_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_instruments_exchange ON instruments (exchange, is_active);

CREATE TABLE IF NOT EXISTS instrument_rejections (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    exchange TEXT NOT NULL,
    instrument_symbol TEXT NOT NULL,
    reason TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT '',
    discovered_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX IF NOT EXISTS idx_instrument_rejections_exchange
    ON instrument_rejections (exchange, id);

CREATE TABLE IF NOT EXISTS discovery_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    exchange TEXT NOT NULL,
    discovered INTEGER NOT NULL DEFAULT 0,
    persisted INTEGER NOT NULL DEFAULT 0,
    rejected INTEGER NOT NULL DEFAULT 0,
    started_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    finished_at TEXT
);

CREATE TABLE IF NOT EXISTS universe_assets (
    asset_symbol TEXT PRIMARY KEY,
    asset_name TEXT NOT NULL DEFAULT '',
    asset_class TEXT NOT NULL DEFAULT 'CRYPTO' CHECK (asset_class IN ('CRYPTO', 'FIAT', 'STABLECOIN', 'COMMODITY')),
    authorised INTEGER NOT NULL DEFAULT 1 CHECK (authorised IN (0, 1)),
    paper_eligible INTEGER NOT NULL DEFAULT 1 CHECK (paper_eligible IN (0, 1)),
    live_eligible INTEGER NOT NULL DEFAULT 0 CHECK (live_eligible IN (0, 1)),
    source TEXT NOT NULL DEFAULT 'discovery',
    first_seen_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    last_seen_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE TABLE IF NOT EXISTS wallet_balances (
    wallet_id TEXT PRIMARY KEY,
    exchange TEXT NOT NULL,
    currency TEXT NOT NULL,
    atomic_scale INTEGER NOT NULL CHECK (atomic_scale > 0),
    holding_units INTEGER NOT NULL DEFAULT 0,
    available_units INTEGER NOT NULL DEFAULT 0,
    reserved_units INTEGER NOT NULL DEFAULT 0 CHECK (reserved_units >= 0),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    CHECK (holding_units = available_units + reserved_units)
);
CREATE INDEX IF NOT EXISTS idx_wallet_exchange ON wallet_balances (exchange, currency);

CREATE TABLE IF NOT EXISTS wallet_ledger (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    wallet_id TEXT NOT NULL,
    entry_type TEXT NOT NULL,
    exchange TEXT NOT NULL,
    currency TEXT NOT NULL,
    atomic_scale INTEGER NOT NULL CHECK (atomic_scale > 0),
    delta_units INTEGER NOT NULL,
    units_after INTEGER NOT NULL,
    reference TEXT NOT NULL DEFAULT '',
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX IF NOT EXISTS idx_wallet_ledger_wallet ON wallet_ledger (wallet_id, id);

CREATE TABLE IF NOT EXISTS strategy_instrument_stats (
    strategy_id TEXT NOT NULL,
    instrument_symbol TEXT NOT NULL,
    exchange TEXT NOT NULL,
    direction TEXT NOT NULL,
    regime_id TEXT NOT NULL,
    timeframe TEXT NOT NULL DEFAULT '5m',
    observations INTEGER NOT NULL DEFAULT 0 CHECK (observations >= 0),
    wins INTEGER NOT NULL DEFAULT 0 CHECK (wins >= 0),
    losses INTEGER NOT NULL DEFAULT 0 CHECK (losses >= 0),
    scratches INTEGER NOT NULL DEFAULT 0 CHECK (scratches >= 0),
    gross_pnl_micro_usdt INTEGER NOT NULL DEFAULT 0,
    net_pnl_micro_usdt INTEGER NOT NULL DEFAULT 0,
    fees_micro_usdt INTEGER NOT NULL DEFAULT 0,
    funding_micro_usdt INTEGER NOT NULL DEFAULT 0,
    distinct_days INTEGER NOT NULL DEFAULT 0 CHECK (distinct_days >= 0),
    oos_observations INTEGER NOT NULL DEFAULT 0 CHECK (oos_observations >= 0),
    oos_net_micro_usdt INTEGER NOT NULL DEFAULT 0,
    lifecycle_state TEXT NOT NULL DEFAULT 'PAPER_EXPLORATION'
        CHECK (lifecycle_state IN ('PAPER_EXPLORATION', 'VERIFIED', 'SUSPENDED')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    PRIMARY KEY (strategy_id, instrument_symbol, direction, regime_id, timeframe, exchange)
);
CREATE INDEX IF NOT EXISTS idx_si_stats_state ON strategy_instrument_stats (lifecycle_state);

CREATE TABLE IF NOT EXISTS combination_outcomes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trade_id TEXT NOT NULL UNIQUE,
    strategy_id TEXT NOT NULL,
    instrument_symbol TEXT NOT NULL,
    exchange TEXT NOT NULL,
    direction TEXT NOT NULL,
    regime_id TEXT NOT NULL,
    timeframe TEXT NOT NULL DEFAULT '5m',
    gross_pnl_micro_usdt INTEGER NOT NULL DEFAULT 0,
    net_pnl_micro_usdt INTEGER NOT NULL DEFAULT 0,
    fees_micro_usdt INTEGER NOT NULL DEFAULT 0,
    funding_micro_usdt INTEGER NOT NULL DEFAULT 0,
    outcome TEXT NOT NULL CHECK (outcome IN ('WIN', 'LOSS', 'SCRATCH')),
    closed_at TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX IF NOT EXISTS idx_combination_combo
    ON combination_outcomes (strategy_id, instrument_symbol, direction, regime_id);

CREATE TABLE IF NOT EXISTS opportunity_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    candidate_id TEXT NOT NULL,
    strategy_id TEXT NOT NULL,
    instrument_symbol TEXT NOT NULL,
    exchange TEXT NOT NULL,
    underlying TEXT NOT NULL,
    assessment_state TEXT NOT NULL DEFAULT '',
    confidence INTEGER NOT NULL DEFAULT 0,
    rank_score INTEGER NOT NULL DEFAULT 0,
    eligible INTEGER NOT NULL DEFAULT 1 CHECK (eligible IN (0, 1)),
    reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX IF NOT EXISTS idx_opportunity_created ON opportunity_events (created_at);

CREATE TABLE IF NOT EXISTS exchange_health (
    exchange TEXT PRIMARY KEY,
    status TEXT NOT NULL DEFAULT 'UNKNOWN',
    last_ok_at TEXT,
    last_error_at TEXT,
    last_error TEXT NOT NULL DEFAULT '',
    consecutive_failures INTEGER NOT NULL DEFAULT 0 CHECK (consecutive_failures >= 0),
    instruments_seen INTEGER NOT NULL DEFAULT 0 CHECK (instruments_seen >= 0),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE TRIGGER IF NOT EXISTS trg_wallet_ledger_no_update
BEFORE UPDATE ON wallet_ledger
BEGIN SELECT RAISE(ABORT, 'wallet_ledger is append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_wallet_ledger_no_delete
BEFORE DELETE ON wallet_ledger
BEGIN SELECT RAISE(ABORT, 'wallet_ledger is append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_combination_no_update
BEFORE UPDATE ON combination_outcomes
BEGIN SELECT RAISE(ABORT, 'combination_outcomes is append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_combination_no_delete
BEFORE DELETE ON combination_outcomes
BEGIN SELECT RAISE(ABORT, 'combination_outcomes is append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_opportunity_no_update
BEFORE UPDATE ON opportunity_events
BEGIN SELECT RAISE(ABORT, 'opportunity_events is append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_opportunity_no_delete
BEFORE DELETE ON opportunity_events
BEGIN SELECT RAISE(ABORT, 'opportunity_events is append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_instrument_rejections_no_update
BEFORE UPDATE ON instrument_rejections
BEGIN SELECT RAISE(ABORT, 'instrument_rejections is append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_instrument_rejections_no_delete
BEFORE DELETE ON instrument_rejections
BEGIN SELECT RAISE(ABORT, 'instrument_rejections is append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_discovery_runs_no_update
BEFORE UPDATE ON discovery_runs
BEGIN SELECT RAISE(ABORT, 'discovery_runs is append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_discovery_runs_no_delete
BEFORE DELETE ON discovery_runs
BEGIN SELECT RAISE(ABORT, 'discovery_runs is append-only'); END;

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
