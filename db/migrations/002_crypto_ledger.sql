-- GENERATED FILE - DO NOT EDIT BY HAND.
-- Source: docs/DATABASE_SCHEMA.md §6 (Phase 2 crypto ledger, T-DOC-07)
-- Regenerate: python3 tools/ci/sync_schema.py
-- Verify:     python3 tools/ci/sync_schema.py --check
--
-- Additive migration. Do not drop or rewrite the 001 base schema.
-- It seeds exactly 120 strategy/regime buckets.

CREATE TABLE IF NOT EXISTS strategy_regime_matrix (
    strategy_id TEXT NOT NULL CHECK (strategy_id IN (
        'STRAT-01', 'STRAT-02', 'STRAT-03', 'STRAT-04', 'STRAT-05',
        'STRAT-06', 'STRAT-07', 'STRAT-08', 'STRAT-09', 'STRAT-10',
        'STRAT-11', 'STRAT-12', 'STRAT-13', 'STRAT-14', 'STRAT-15',
        'STRAT-16', 'STRAT-17', 'STRAT-18', 'STRAT-19', 'STRAT-20')),
    regime_id TEXT NOT NULL CHECK (regime_id IN (
        'REG-01', 'REG-02', 'REG-03', 'REG-04', 'REG-05', 'REG-06')),
    wins_counter INTEGER NOT NULL DEFAULT 0 CHECK (wins_counter BETWEEN 0 AND 9),
    losses_counter INTEGER NOT NULL DEFAULT 0 CHECK (losses_counter BETWEEN 0 AND 9),
    experience_score INTEGER NOT NULL DEFAULT 0,
    total_promotions INTEGER NOT NULL DEFAULT 0 CHECK (total_promotions >= 0),
    total_demotions INTEGER NOT NULL DEFAULT 0 CHECK (total_demotions >= 0),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    PRIMARY KEY (strategy_id, regime_id)
);
CREATE INDEX IF NOT EXISTS idx_matrix_regime ON strategy_regime_matrix (regime_id);

WITH strategy_ids(strategy_id) AS (
    VALUES ('STRAT-01'), ('STRAT-02'), ('STRAT-03'), ('STRAT-04'), ('STRAT-05'),
           ('STRAT-06'), ('STRAT-07'), ('STRAT-08'), ('STRAT-09'), ('STRAT-10'),
           ('STRAT-11'), ('STRAT-12'), ('STRAT-13'), ('STRAT-14'), ('STRAT-15'),
           ('STRAT-16'), ('STRAT-17'), ('STRAT-18'), ('STRAT-19'), ('STRAT-20')
),
regime_ids(regime_id) AS (
    VALUES ('REG-01'), ('REG-02'), ('REG-03'),
           ('REG-04'), ('REG-05'), ('REG-06')
)
INSERT OR IGNORE INTO strategy_regime_matrix
    (strategy_id, regime_id, wins_counter, losses_counter,
     experience_score, total_promotions, total_demotions)
SELECT strategy_id, regime_id, 0, 0, 0, 0, 0
FROM strategy_ids CROSS JOIN regime_ids;

CREATE TABLE IF NOT EXISTS score_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trade_id TEXT NOT NULL UNIQUE,
    strategy_id TEXT NOT NULL,
    regime_id TEXT NOT NULL,
    outcome TEXT NOT NULL CHECK (outcome IN ('WIN', 'LOSS', 'SCRATCH')),
    score_delta INTEGER NOT NULL CHECK (score_delta IN (-5, 0, 10)),
    net_pnl_micro_usdt INTEGER NOT NULL DEFAULT 0,
    r_multiple_x10000 INTEGER,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX IF NOT EXISTS idx_score_events_bucket
    ON score_events (strategy_id, regime_id);

CREATE TABLE IF NOT EXISTS market_candles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    instrument_symbol TEXT NOT NULL,
    underlying TEXT NOT NULL CHECK (underlying IN ('BTC', 'ETH', 'SOL', 'XRP')),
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

CREATE TABLE IF NOT EXISTS orders (
    order_id TEXT PRIMARY KEY,
    trade_id TEXT NOT NULL,
    instrument_symbol TEXT NOT NULL,
    underlying TEXT NOT NULL CHECK (underlying IN ('BTC', 'ETH', 'SOL', 'XRP')),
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
CREATE INDEX IF NOT EXISTS idx_orders_trade ON orders (trade_id);
CREATE INDEX IF NOT EXISTS idx_orders_status ON orders (status);

CREATE TABLE IF NOT EXISTS risk_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    gate_id TEXT NOT NULL,
    candidate_id TEXT,
    verdict TEXT NOT NULL CHECK (verdict IN ('APPROVE', 'VETO')),
    reason TEXT NOT NULL DEFAULT '',
    metrics_json TEXT NOT NULL DEFAULT '{}',
    cost_model_version TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX IF NOT EXISTS idx_risk_events_created ON risk_events (created_at);

CREATE TABLE IF NOT EXISTS market_regime_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    instrument_symbol TEXT NOT NULL,
    candle_open_at TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('CLASSIFIED', 'INSUFFICIENT_DATA')),
    regime_id TEXT CHECK (regime_id IS NULL OR regime_id IN (
        'REG-01', 'REG-02', 'REG-03', 'REG-04', 'REG-05', 'REG-06')),
    matched_rule TEXT NOT NULL CHECK (matched_rule IN (
        'G0', 'G1', 'G2', 'G3', 'G4', 'G5', 'G6', 'G7')),
    bars_5m INTEGER NOT NULL CHECK (bars_5m BETWEEN 0 AND 2016),
    feed_latency_ms INTEGER CHECK (feed_latency_ms IS NULL OR feed_latency_ms >= 0),
    indicators_json TEXT NOT NULL DEFAULT '{}',
    previous_regime_id TEXT,
    transition_flag INTEGER NOT NULL DEFAULT 0 CHECK (transition_flag IN (0, 1)),
    evaluated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    UNIQUE (instrument_symbol, candle_open_at),
    CHECK ((status = 'CLASSIFIED') = (regime_id IS NOT NULL))
);

CREATE TABLE IF NOT EXISTS fx_conversions (
    conversion_id TEXT PRIMARY KEY,
    from_currency TEXT NOT NULL CHECK (from_currency IN ('USDT', 'INR')),
    to_currency TEXT NOT NULL CHECK (to_currency IN ('USDT', 'INR')),
    rate_e8 INTEGER NOT NULL CHECK (rate_e8 > 0),
    amount_from_micro_usdt INTEGER CHECK (amount_from_micro_usdt IS NULL OR amount_from_micro_usdt > 0),
    amount_from_paise INTEGER CHECK (amount_from_paise IS NULL OR amount_from_paise > 0),
    amount_to_micro_usdt INTEGER CHECK (amount_to_micro_usdt IS NULL OR amount_to_micro_usdt > 0),
    amount_to_paise INTEGER CHECK (amount_to_paise IS NULL OR amount_to_paise > 0),
    reference TEXT NOT NULL DEFAULT '',
    converted_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    CHECK (from_currency <> to_currency),
    CHECK (
        (from_currency = 'USDT' AND to_currency = 'INR'
         AND amount_from_micro_usdt IS NOT NULL AND amount_to_paise IS NOT NULL
         AND amount_from_paise IS NULL AND amount_to_micro_usdt IS NULL)
        OR
        (from_currency = 'INR' AND to_currency = 'USDT'
         AND amount_from_paise IS NOT NULL AND amount_to_micro_usdt IS NOT NULL
         AND amount_from_micro_usdt IS NULL AND amount_to_paise IS NULL)
    )
);

CREATE TABLE IF NOT EXISTS tax_reserve_entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trade_id TEXT NOT NULL,
    currency TEXT NOT NULL CHECK (currency IN ('USDT', 'INR')),
    amount_micro_usdt INTEGER CHECK (amount_micro_usdt IS NULL OR amount_micro_usdt >= 0),
    amount_paise INTEGER CHECK (amount_paise IS NULL OR amount_paise >= 0),
    rate_e8 INTEGER NOT NULL CHECK (rate_e8 > 0),
    basis TEXT NOT NULL DEFAULT 'TDS_194S',
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    CHECK (
        (currency = 'USDT' AND amount_micro_usdt IS NOT NULL AND amount_paise IS NULL)
        OR
        (currency = 'INR' AND amount_paise IS NOT NULL AND amount_micro_usdt IS NULL)
    )
);

CREATE TABLE IF NOT EXISTS account_balances (
    account_id TEXT NOT NULL,
    currency TEXT NOT NULL CHECK (currency IN ('USDT', 'INR')),
    balance_micro_usdt INTEGER CHECK (balance_micro_usdt IS NULL OR typeof(balance_micro_usdt) = 'integer'),
    balance_paise INTEGER CHECK (balance_paise IS NULL OR typeof(balance_paise) = 'integer'),
    peak_equity_micro_usdt INTEGER NOT NULL DEFAULT 0 CHECK (peak_equity_micro_usdt >= 0),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    PRIMARY KEY (account_id, currency),
    CHECK (
        (currency = 'USDT' AND balance_micro_usdt IS NOT NULL AND balance_paise IS NULL)
        OR
        (currency = 'INR' AND balance_paise IS NOT NULL AND balance_micro_usdt IS NULL)
    )
);

CREATE TABLE IF NOT EXISTS account_equity_snapshots (
    account_id TEXT NOT NULL,
    snapshot_date TEXT NOT NULL,
    cash_micro_usdt INTEGER NOT NULL,
    unrealized_pnl_micro_usdt INTEGER NOT NULL,
    equity_micro_usdt INTEGER NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    PRIMARY KEY (account_id, snapshot_date)
);

CREATE TABLE IF NOT EXISTS system_config (
    config_key TEXT PRIMARY KEY,
    config_value TEXT NOT NULL,
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE TABLE IF NOT EXISTS trade_risk (
    trade_id TEXT PRIMARY KEY,
    margin_requirement_micro_usdt INTEGER NOT NULL CHECK (margin_requirement_micro_usdt >= 0),
    r_contract_micro_usdt INTEGER NOT NULL CHECK (r_contract_micro_usdt >= 0),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

INSERT OR IGNORE INTO system_config (config_key, config_value)
VALUES ('USDT_INR_REFERENCE_RATE_PAISE', '8850');

CREATE TRIGGER IF NOT EXISTS trg_score_events_no_update
BEFORE UPDATE ON score_events
BEGIN SELECT RAISE(ABORT, 'score_events is append-only'); END;

CREATE TRIGGER IF NOT EXISTS trg_score_events_no_delete
BEFORE DELETE ON score_events
BEGIN SELECT RAISE(ABORT, 'score_events is append-only'); END;

CREATE TRIGGER IF NOT EXISTS trg_risk_events_no_update
BEFORE UPDATE ON risk_events
BEGIN SELECT RAISE(ABORT, 'risk_events is append-only'); END;

CREATE TRIGGER IF NOT EXISTS trg_risk_events_no_delete
BEFORE DELETE ON risk_events
BEGIN SELECT RAISE(ABORT, 'risk_events is append-only'); END;

CREATE TRIGGER IF NOT EXISTS trg_fx_conversions_no_update
BEFORE UPDATE ON fx_conversions
BEGIN SELECT RAISE(ABORT, 'fx_conversions is append-only'); END;

CREATE TRIGGER IF NOT EXISTS trg_fx_conversions_no_delete
BEFORE DELETE ON fx_conversions
BEGIN SELECT RAISE(ABORT, 'fx_conversions is append-only'); END;

CREATE TRIGGER IF NOT EXISTS trg_tax_reserve_no_update
BEFORE UPDATE ON tax_reserve_entries
BEGIN SELECT RAISE(ABORT, 'tax_reserve_entries is append-only'); END;

CREATE TRIGGER IF NOT EXISTS trg_tax_reserve_no_delete
BEFORE DELETE ON tax_reserve_entries
BEGIN SELECT RAISE(ABORT, 'tax_reserve_entries is append-only'); END;
