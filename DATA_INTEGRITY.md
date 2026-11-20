# SANDWICH — DATA INTEGRITY AND RECOVERY

**Document ID:** `DOC-SW-DATA-001`
**Version:** `2.0.0`
**Status:** `ENFORCED — ACTIVE ENGINE`

This document states the integrity properties the active engine relies on and
where each is enforced.

---

## 1. SQLite

- WAL journal, `synchronous = FULL`, foreign keys on, 30s busy timeout.
- One shared connection guarded by a re-entrant lock. Every multi-row write
  uses `BEGIN IMMEDIATE` and rolls back on any error.
- Money and base assets are integers (`*_paise`, `*_micro_usdt`, `*_satoshi`).
  No `REAL` column is permitted; `db.verify_schema` fails boot on one.
- Append-only: `risk_events`, `score_events`, `exit_events`,
  `funding_payments`, `bucket_events`, `signal_events`, `market_assessments`,
  `constitutional_audit_log`, `ledger_entries`, `fx_conversions`,
  `tax_reserve_entries`. Update/delete triggers abort.
- `pipeline_funnel` is the only upsert counter; it is observational and cannot
  approve a trade.

## 2. Identity and idempotency

| Object | Identity | Duplicate behaviour |
|---|---|---|
| Original signal event | `signal_key = strategy:underlying:closed_bar:direction`, UNIQUE | reject, record `rejected_duplicate_signal` |
| Parent trade | `trade_id` derived from the signal key | matcher/direct duplicate check |
| Closed trade score | `score_events.trade_id` UNIQUE | second score raises and rolls back |
| Funding cycle | `funding_payments (trade_id, funding_at)` UNIQUE | `INSERT OR IGNORE`, position accrual guarded |
| Assessment | `market_assessments (instrument_symbol, candle_open_at)` UNIQUE | `INSERT OR IGNORE` |

A repeat of the same closed bar cannot open a second trade. The next closed bar
is a new event with a new `trade_id`.

## 3. Parent/child consistency

- An option parent is all legs or none. A missing quote for any leg raises
  before commit; no partial parent can exist.
- An expired parent is settled at intrinsic; it cannot remain open because the
  entry scanner stopped.
- A parent is reported closed only after every leg's `positions` row is
  `CLOSED` in the same transaction.
- `POWER_OFF` is refused while any position is not `CLOSED` (application rule
  and SQLite trigger).

## 4. Clock, timezone and boundaries

- Persisted timestamps are ISO-8601 UTC.
- The synthetic accounting epoch remains 00:00 UTC for equity snapshots.
- The 50-entry operational counter uses the Asia/Kolkata calendar day (+05:30,
  no DST). `funnel.day_bounds_utc` converts the IST day to UTC bounds exactly.
- Option settlement uses the instrument's own `expiry_at`, never a fixed clock.
- Funding uses 00:00/08:00/16:00 UTC.

## 5. Candles

- Only closed five-minute bars are accepted. The REST adapter filters a forming
  bar; the WebSocket adapter holds it until the next bar starts.
- Out-of-order or duplicate bars are rejected by `CandleRing.add`.
- The ring and `market_candles` are capped at 2,016 bars per symbol.
- A gap is recovered by one closed-bar catch-up fetch; each accepted bar is
  evaluated once. Hydration retries below 160 bars.
- Invalid OHLC, duplicate open times and non-finite prices fail the regime and
  assessment closed.

## 6. Feed, tickers and books

- A ticker older than 5 seconds is a Sentinel oracle veto.
- The sweep refreshes public tickers when stale; this repairs freshness, it does
  not relax the age gate.
- A dead socket is restarted by the lifecycle sweep; teardown still happens in
  `POWER_OFF`.
- A crossed or locked book is rejected before matching.
- Missing depth falls back to the ticker quote with a one-level size and the
  20-bps illiquidity step; it is never treated as deeper than it is.

## 7. Restart recovery

On boot:

1. migrations 001–004 apply idempotently (003 only if the register tables
   predate amendment 2.0.0);
2. the paper account is seeded once;
3. rings rehydrate from persisted candles;
4. open positions remain open and are picked up by the position manager on the
   first sweep;
5. buckets, score events, exits, funding and promotions are read back, not
   replayed.

A restart cannot duplicate an entry, exit, fee, score or promotion because every
write is keyed or append-only.

## 8. Reconciliation checks

- `db.verify_schema` requires all tables and append-only triggers.
- The 120-bucket seed is checked at boot.
- `positions` cannot transition illegally (`trg_position_transition`).
- A parent with legs that disagree on strategy or regime fails settlement.
- A missing `R_plan` fails classification; a zero/negative denominator fails
  closed.
- An exit failure leaves the position open and is retried, never silently
  closed.

## 9. Known limitations (visible, not hidden)

- Paper fills are all-or-nothing; there is no partial-fill state. This makes an
  inconsistent partial parent structurally impossible but does not simulate a
  real partial fill.
- Greeks may come from the public ticker or a BSM fallback; the fallback is
  identified in the code and is not presented as an exchange measurement.
- Live INR spot routing waits for the statutory conversion wiring; until then
  it fails closed.
- Funding uses the public ticker rate; a missing rate skips the cycle and is
  visible in the absence of a `funding_payments` row.

---

## AMENDMENT 3.0.0 — MULTI-VENUE INTEGRITY

- Instruments, candles, orders and positions carry `exchange`; symbols are
  namespaced. The dynamic universe is persisted in `universe_assets`.
- `exchange_health` records last success, last failure, consecutive failures and
  product count. A delisted/suspended product is set inactive; it cannot
  dispatch.
- `wallet_ledger`, `combination_outcomes` and `opportunity_events` are
  append-only. `strategy_instrument_stats` is an aggregate updated in the
  settlement transaction.
- Partial fills are pro-rata across all legs; an inconsistent partial parent is
  not representable. Settlement remains one transaction and one score event.
- A stale venue is excluded from the readiness quorum after two bar intervals;
  it cannot freeze the other venues. Its health row records the failure.
- Every order/position/score/exit carries venue, instrument, strategy, regime,
  signal key and rank provenance.

---

## AMENDMENT 3.0.1 — RESILIENT DISCOVERY

- Product persistence uses one savepoint per instrument. A constraint failure
  rolls back only that row.
- `instrument_rejections` is append-only and records exchange, symbol, reason
  and detail for every rejected product. Rejections are deduplicated.
- `discovery_runs` records discovered, persisted and rejected counts per venue.
- A discovery persistence failure writes an ERROR system log; it is no longer
  swallowed.
- Exchange health is updated after persistence, not only after the HTTP fetch.
- The active evaluation set is selected from persisted eligible instruments and
  refreshed every five minutes. New instruments are added without restart.

### Native INR reconciliation
`wallet.reconciliation` compares stablecoin+INR cash to the legacy account
mirror, checks open/closed positions and duplicate score events. Native INR
entry/exit synchronizes the mirror atomically. A restart reconciliation test is
part of the acceptance suite.

### INR paper allocation
A one-time 10,00,000 INR paper allocation is recorded as
`INITIAL_INR_ALLOCATION`. It is internal simulated capital, never a real
deposit. Wallet reconciliation includes its USDT-equivalent value in the
initial capital and verifies the full NAV identity.

### Fill-anchored exit plans
A direct position's stop and target are checked against the actual fill. If
slippage moves a long fill above its planned target, both levels are shifted by
the same planned distances so the position cannot be classified as a winner at
entry. This is covered by `FillAnchoredPlanTests`.

### Full NAV identity
Reconciliation values open options from the live underlying index (intrinsic),
includes entry GST and accrued funding, and reconciles TDS reserves separately.
The live paper portfolio must satisfy `cash + spot inventory + option
unrealised = initial + realised - open costs + open unrealised - funding`
within rounding.

### Native INR routing
Delta INR spot pairs are held in a separate `SPOT_INR` bucket so symbol
ordering cannot shadow them with USD pairs. Native INR entry/exit remains
paise-native and paper-only.

### Displayed wallet reconciliation
The dashboard shows the same reconciliation data as `/api/wallet`: wallet
versus ledger, wallet versus the legacy account mirror, realised P&L versus
closed positions (including TDS), open marks, NAV and expected NAV. Native INR
positions are displayed from `entry_price_paise`, never a converted guess.
