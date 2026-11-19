# SANDWICH — DATABASE SCHEMA

**Document ID:** `DOC-SW-DB-001`  
**Version:** `5.0.0-LOCKED`
**Status:** `PERMANENT — VENUE-INDEPENDENT MULTI-ASSET LEDGER`
**Phase:** `1.0.0-ACTIVE`

This document owns the canonical DDL. `db/migrations/001_schema.sql` is generated
from the block below by `tools/ci/sync_schema.py`; a hand edit to the migration is
a defect and `make verify` fails.

---

## 1. PERSISTENCE CONTRACT

1. SQLite in WAL mode (`PRAGMA journal_mode = WAL`).
2. Full synchronous durability (`PRAGMA synchronous = FULL`).
3. Integer-only financial and asset storage. No `REAL` column exists.
4. Timestamps are ISO-8601 UTC. IST is presentation only.
5. The migration file is generated; this document is the single DDL source.
6. The PowerGate invariant is enforced by `trg_power_off_guard` and application
   logic: `POWER_OFF` is refused while any position has `status <> 'CLOSED'`.
7. Migration `004` (amendment 2.0.0) adds the idempotency, assessment, funnel,
   exit, funding, bucket-event and capability tables. It is additive and runs
   on every boot after `003`.

---

## 2. CRYPTO DOMAIN

### 2.1 Instruments

- Underlyings: the Constitution Annex A register. At ratification the option
  chains are `BTC` and `ETH`; perpetual hedges are `BTC`, `ETH`, `SOL` and
  `XRP`.
- Types: `CALL`, `PUT`, `PERP`, `SPOT`.
- Settlement: `USDT` or `INR`.
- Symbols follow the venue format, e.g. `C-BTC-90000-261120`,
  `P-ETH-3200-261120`.
- Strike width, tick size, lot size and multiplier are metadata, never
  hard-coded constants.

### 2.2 Integer scales

| Denomination | Column suffix | Scale | Example |
|---|---|---|---|
| INR | `_paise` | 1 INR = 100 paise | ₹25,000 = `2500000` |
| USDT | `_micro_usdt` | 1 USDT = 1,000,000 micro-USDT | 2,500 USDT = `2500000000` |
| BTC base quantity | `_satoshi` | 1 BTC = 100,000,000 satoshi | 0.01 BTC = `1000000` |
| Funding rate | `_e8` | rate × 100,000,000 | 0.01% = `10000` |

A row declares one settlement currency. USDT and INR monetary columns may not be
populated together. BTC-settled P&L is converted to micro-USDT at the settlement
mark; BTC base quantity is recorded in satoshi.

### 2.3 Time model

- Continuous 24/7 trading.
- Synthetic accounting epoch: 00:00 UTC daily.
- Option settlement: the instrument's own `expiry_at` (BTC/ETH options settle at
  12:00 UTC and XAUT at 16:00 UTC at ratification). Never a fixed clock time.
- Perpetual funding: 00:00, 08:00, 16:00 UTC.
- Multi-day holds are permitted; expired options must settle or close.

---

## 3. FULL DDL

```sql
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
```

---

## 4. INVARIANTS

- `trg_power_off_guard` makes the `POWER_OFF` invariant impossible to bypass.
- Audit and ledger tables reject `UPDATE` and `DELETE`.
- A position may only be `CLOSED` when `closed_at` is set.
- USDT and INR monetary columns are mutually exclusive on a row.
- Options require strike and expiry; perpetuals forbid both.
- Financial and asset columns are integer; no `REAL` column exists.
- `funding_rates` is unique per instrument and funding timestamp.
- The schema is seeded with exactly one `system_state` row in `POWER_OFF`.

---

## 5. MIGRATIONS

`001_schema.sql` is the frozen base schema. `002_crypto_ledger.sql` is the Phase 2
additive ledger migration generated from §6.

```bash
make schema   # regenerate both migrations from this document
make verify   # fail if either migration is stale
```

The Phase 2 migration is additive and idempotent; it does not rewrite or drop
any `001` table or row.

---

## 6. PHASE 2 DDL — `002_crypto_ledger.sql`

This block is the canonical source for the additive Phase 2 migration. It creates
eight tables, the 120-bucket seed, the candle horizon/cap triggers, and
append-only guards. It does not alter the `001` tables.

```sql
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
```

### 6.1 Migration rules

- Additive only by default; no `DROP`, no destructive `ALTER`, no rewrite of
  `001`. Migration `004` is purely additive.
- **Amendment 2.0.0 exception.** Migration `003` also adds the `SPOT`
  instrument class and the `quote_currency` column. It is still a
  copy-and-rename rebuild and runs only behind the capability guard.
- **Amendment 1.3.0 exception.** Widening an existing `CHECK` constraint cannot
  be expressed as an additive statement in SQLite. Migration `003` therefore
  rebuilds `instruments`, `positions`, `market_candles` and `orders` by
  copy-and-rename: every row is preserved, no column is dropped, and the
  affected indexes and triggers are recreated verbatim. The rebuild runs once,
  behind the capability guard in `app/db.py`, and is idempotent on replay.
- `account_balances`, `account_equity_snapshots`, `system_config` and
  `trade_risk` are additive Phase-2 tables; `positions` data remains frozen and
  is copied byte-for-byte by `003`.
- `trade_risk` carries the parent margin and planned-risk registers (atomic
  micro-USDT) because
  `positions` rows are per leg and must not duplicate a parent-level amount.
- `INSERT OR IGNORE` seeds 20 × 6 = **120** buckets and preserves scores on
  replay.
- Counters are constrained to `0…9`.
- Candle inserts older than seven days abort; the per-symbol rolling cap keeps
  at most 2,016 bars.
- Score, risk, FX and tax-reserve ledgers are append-only.
- Monetary columns use only `*_micro_usdt` or `*_paise` integers.

### 6.2 Universe widening and multi-venue shape (migration 003)

Owner amendment 3.0.0 makes the register discoverable and the instruments
multi-venue. Migration `003` rebuilds `instruments`, `positions`,
`market_candles` and `orders` by copy-and-rename. It removes the fixed
underlying CHECK (the authorised set is the persisted `universe_assets` table
and the runtime register), adds `exchange`, `base_currency`, quantity precision,
order-size, trading-status and eligibility columns, and admits the `FUTURE`
instrument class. No row is dropped; old rows default to `DELTA_INDIA` and
`USDT`. `make schema` writes `db/migrations/003_underlying_check.sql`.

```sql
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
```
### 6.3 Engine expansion (migration 004)

Owner amendment 2.0.0 adds seven observational/execution tables. They are
purely additive: no `001`/`002`/`003` object is altered. The tables record the
directional assessment, the signal idempotency key, the rejection funnel, exit
reasons, funding payments, promotion/demotion events and the venue capability
matrix. `pipeline_funnel` is an upsert counter; the other six are append-only
where a historical record matters.

```sql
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
```

Migration `004` is applied unconditionally and idempotently on every boot after
`003`. `instrument_capabilities` is a snapshot of the public metadata check; it
does not authorise trading by itself.

### 6.4 Multi-asset event tables (migration 005)

Amendment 3.0.0 removes the remaining four-asset CHECK from the append-only
event tables and adds the `exchange` column. The tables are rebuilt by
copy-and-rename; every row and every trigger is preserved. `make schema` writes
`db/migrations/005_multi_asset_check.sql`; `app/db.py` applies it only when an
old four-asset CHECK is detected.

```sql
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
```

### 6.5 Quote-currency widening (migration 006)

Amendment 3.0.1 admits USDC and FDUSD as instrument quote currencies for
paper trading. Settlement remains USDT unless the instrument is INR-settled.
The two tables carrying the quote CHECK are rebuilt by copy-and-rename.

```sql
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
```
