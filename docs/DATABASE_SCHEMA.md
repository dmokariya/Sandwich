# SANDWICH — DATABASE SCHEMA

**Document ID:** `DOC-SW-DB-001`  
**Version:** `2.2.0-LOCKED`  
**Status:** `PERMANENT — CRYPTO OPTIONS FREEZE`  
**Phase:** `0.3.0-INIT`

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

---

## 2. CRYPTO DOMAIN

### 2.1 Instruments

- Underlyings: `BTC`, `ETH`.
- Types: `CALL`, `PUT`, `PERP`.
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
- Option settlement: 08:00 UTC per expiry cycle.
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
    instrument_symbol TEXT PRIMARY KEY,
    underlying TEXT NOT NULL CHECK (underlying IN ('BTC', 'ETH')),
    instrument_type TEXT NOT NULL CHECK (instrument_type IN ('CALL', 'PUT', 'PERP')),
    settlement_currency TEXT NOT NULL CHECK (settlement_currency IN ('USDT', 'INR')),
    tick_size_micro_usdt INTEGER NOT NULL CHECK (tick_size_micro_usdt > 0),
    strike_price_micro_usdt INTEGER,
    lot_size INTEGER NOT NULL CHECK (lot_size > 0),
    contract_multiplier INTEGER NOT NULL CHECK (contract_multiplier > 0),
    expiry_at TEXT,
    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    synced_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    CHECK (
        (instrument_type = 'PERP' AND expiry_at IS NULL AND strike_price_micro_usdt IS NULL)
        OR (instrument_type IN ('CALL', 'PUT') AND expiry_at IS NOT NULL AND strike_price_micro_usdt IS NOT NULL)
    )
);
CREATE INDEX IF NOT EXISTS idx_instruments_underlying ON instruments (underlying, expiry_at);
CREATE INDEX IF NOT EXISTS idx_instruments_active ON instruments (is_active);

CREATE TABLE IF NOT EXISTS positions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    reference TEXT NOT NULL UNIQUE,
    trade_id TEXT,
    instrument_symbol TEXT,
    underlying TEXT CHECK (underlying IS NULL OR underlying IN ('BTC', 'ETH')),
    instrument_type TEXT CHECK (instrument_type IS NULL OR instrument_type IN ('CALL', 'PUT', 'PERP')),
    settlement_currency TEXT CHECK (settlement_currency IS NULL OR settlement_currency IN ('USDT', 'INR')),
    strike_price_micro_usdt INTEGER,
    contract_multiplier INTEGER CHECK (contract_multiplier IS NULL OR contract_multiplier > 0),
    lot_size INTEGER CHECK (lot_size IS NULL OR lot_size > 0),
    btc_quantity_satoshi INTEGER CHECK (btc_quantity_satoshi IS NULL OR btc_quantity_satoshi >= 0),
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

## 5. MIGRATION FREEZE

The DDL block above is the current canonical physical schema. Its generated
migration is frozen and must remain byte-identical:

```bash
make verify   # checks migration sync; do not regenerate during the freeze
```

The `0.3.0-INIT` paperwork freeze intentionally does **not** generate a new
migration. The Phase 2 contracts below are normative for the reviewed migration
that follows owner sign-off.

---

## 6. PHASE 2 LEDGER CONTRACT (FROZEN, NOT YET PHYSICAL)

These tables are required by `LEARNING_ENGINE.md`, `RISK_MANAGEMENT.md` and the
Constitution. They are documented as contracts only; no migration is generated
in this phase.

### 6.1 `strategies` — exactly 20 rows

Columns: `strategy_id` (`STRAT-01`…`STRAT-20`), `name`, `family`
(`SCALP`, `MOMENTUM`, `DIRECTIONAL_SPREAD`, `RANGE_THETA`, `VOL_EVENT`,
`CALENDAR`), `payoff_signature`, `is_active`, `version`.
Primary key: `strategy_id`. `payoff_signature` must be unique.

### 6.2 `strategy_regime_matrix` — exactly 120 rows

Columns: `strategy_id`, `regime_id`, `wins_counter` (0…9),
`losses_counter` (0…9), `experience_score` (unbounded integer),
`total_promotions`, `total_demotions`, `updated_at`.
Primary key: `(strategy_id, regime_id)`. There are no cross-bucket writes.

### 6.3 `score_events` — append-only

Columns: `id`, `trade_id` (UNIQUE), `strategy_id`, `regime_id`,
`outcome` (`WIN`/`LOSS`/`SCRATCH`), `score_delta` (`+10`/`−5`/`0`),
`net_pnl_atomic`, `r_multiple_x10000`, `created_at`.
`UPDATE` and `DELETE` are rejected. One row per terminal parent trade.

### 6.4 `trades` — parent lifecycle

Columns: `trade_id`, `strategy_id`, `regime_id`, `instrument_symbol`,
`underlying`, `settlement_currency`, `contract_multiplier`, `fx_conversion_id`,
`lots` (baseline 1), `status`, `entry_at`, `exit_at`, `gross_pnl_atomic`,
`exchange_fee_atomic`, `gst_atomic`, `tds_reserve_atomic`, `funding_atomic`,
`net_pnl_atomic`, `r_plan_atomic`, `r_contract_atomic`, `cost_model_version`.
`CLOSED` requires `exit_at`. Entry risk fields are immutable.
`0 < r_plan_atomic ≤ r_contract_atomic`.

### 6.5 `market_candles` — seven-day horizon

Columns: `instrument_symbol`, `candle_open_at`, `open`, `high`, `low`,
`close`, `volume`, `bar_seconds`, `ingested_at`.
Unique `(instrument_symbol, candle_open_at)`.

A before-insert horizon trigger rejects `candle_open_at` older than
`now − 7 days`; an epoch purge deletes expired rows. No table, index or query
path may return a bar older than 2,016 five-minute bars.

### 6.6 `orders` and `risk_events`

- `orders`: paper-only leg lifecycle, parent link, side, quantity, fill price,
  status, `cost_model_version`.
- `risk_events`: append-only `gate_id`, candidate, verdict, reason, metrics,
  timestamp. No update/delete.

### 6.7 `market_regime_history`

Columns: `instrument_symbol`, `candle_open_at`, `status`, `regime_id`,
`matched_rule`, `bars_5m`, `feed_latency_ms`, `indicators_json`,
`previous_regime_id`, `transition_flag`, `evaluated_at`.
Unique `(instrument_symbol, candle_open_at)`.

### 6.8 `fx_conversions` — optional explicit currency bridge

Columns: `conversion_id`, `from_currency` (`USDT`/`INR`), `to_currency`,
`rate_e8` (conversion rate × 10^8), `amount_from_atomic`, `amount_to_atomic`,
`reference`, `converted_at`.
Unique `conversion_id`. A conversion is never implicit; every paise/micro-USDT
bridge cites one row.

### 6.9 `tax_reserve_entries` — TDS reserve bucket

Columns: `id`, `trade_id`, `currency`, `amount_atomic`, `rate_e8`,
`basis`, `created_at`. Append-only. The TDS reserve is excluded from margin and
new-entry buying power. The 30% VDA reporting note is not posted here.

### 6.10 Contract metadata

`contract_multiplier` is authoritative from `instruments`. The BTC `0.001` and
ETH `0.01` test fallbacks are not production defaults and never override a live
contract specification. Missing metadata is a veto.

### 6.11 Migration rule

No second DDL source and no hand-written migration. The reviewed Phase 2
migration must be generated from this document only after owner sign-off.
