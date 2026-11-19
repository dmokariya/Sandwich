# SANDWICH — ARCHITECTURE

**Document ID:** `DOC-SW-ARCH-001`  
**Version:** `1.1.0-DRAFT`  
**Status:** `OWNER BASELINE — PENDING RATIFICATION`  
**Phase:** `0.1.1-INIT`

This document fixes the topology, state machine, persistence contract, cost
engine, risk sentinel, regime waterfall and the twenty strategy contracts.

> Physical implementation of the quantitative layers is Phase 2. The Phase 1
> runtime remains the governed scaffold: port 6262, SQLite harness, PowerGate and
> governance gates only.

---

## 1. RESOLVED ARCHITECTURAL VECTORS

| Vector | Resolution |
|---|---|
| Venue | NSE indices via read-only Zerodha Kite endpoints |
| Universe | NIFTY 50, BANKNIFTY, FINNIFTY |
| Instruments | European-style cash-settled index options |
| Session | 09:15–15:30 IST, intraday only |
| Pre-market | 08:30–09:00 IST sync and warm-up |
| Entry freeze | 14:45 IST |
| Terminal square-off | 15:15 IST |
| Portfolio seal | 15:30 IST |
| Daily target | 50 paper trades, never forced |
| Matrix | Exactly 20 strategies × 6 regimes = 120 buckets |
| Risk | Layer 4 out-of-band veto |
| Memory | 7 calendar days; ≤ 375 five-minute bars |
| Warm-up | 160 bars |
| Money | Integer paise |
| Runtime | Python 3.11+ (ADR-001); `127.0.0.1:6262` |
| Telemetry | On-demand in `POWER_OFF`; SSE when live (ADR-002) |

---

## 2. TOPOLOGY

```text
                    Operator browser (localhost)
                               │
                               ▼
                    ┌─────────────────────┐
                    │ Web Server :6262    │
                    │ loopback only       │
                    └─────────┬───────────┘
                              │
                              ▼
                    ┌─────────────────────┐
                    │ State Sentinel      │
                    │ four-tier PowerGate │
                    └─────────┬───────────┘
                              │
                              ▼
                    ┌─────────────────────┐
                    │ SQLite WAL + FULL   │
                    │ integer-paise ledger│
                    └─────────┬───────────┘
                              │
                              ▼
                    ┌─────────────────────┐
                    │ Ingestion Gateway   │  read-only
                    │ Kite ticks/candles  │  Phase 2
                    └─────────┬───────────┘
                              │
                              ▼
                    ┌─────────────────────┐
                    │ Execution Engine    │  paper only
                    │ multi-leg atomic    │  Phase 2
                    └─────────────────────┘

     ┌──────────────────────────────────────────────┐
     │ Layer 4 Risk Sentinel (out-of-band)          │
     │ unconditional veto over every candidate      │
     └──────────────────────────────────────────────┘
                    ─── veto ───► execution gate
```

Rules:

1. The Web Server is the only listener and binds `127.0.0.1:6262`.
2. The State Sentinel is the sole authority for operational state.
3. Every state change, risk verdict and trade outcome is persisted.
4. Ingestion is read-only; no order-submission path exists.
5. Risk is out-of-band and cannot be overridden by strategy or score.
6. A missing risk verdict is a veto.

---

## 3. PROCESS AND CONCURRENCY MODEL

**ADR-001:** Python 3.11+ single-process daemon with:

- an `asyncio` event loop for read-only tick ingestion and timers;
- one bounded evaluator worker for regime and strategy computation;
- one SQLite writer path; no shared connection across concurrent writers;
- no Rust/Go rewrite, no second server, no bundled web framework.

`POWER_OFF` owns no event-loop tasks and no workers. The listener blocks on
`accept`; there is no keep-alive bus, retry loop or scheduler in that state.

Telemetry follows **ADR-002**: on-demand snapshot in `POWER_OFF`; Server-Sent
Events only while `POWER_ON` or `AUTOTRADER_RUNNING`; no client polling.

---

## 4. FOUR-TIER POWERGATE

| State | Dashboard | Workers | Entries |
|---|---|---|---|
| `POWER_OFF` | Read-only except explicit `POWER_ON` | None | None |
| `POWER_ON` | Controls + telemetry | Ingestion init only | Paused |
| `AUTOTRADER_RUNNING` | Controls + live telemetry | Evaluation loop permitted | Active (paper) |
| `TAKE_BREAK` | Mandatory disposition modal | Scanning paused | Paused |

### 4.1 Transitions

| From | To | Precondition |
|---|---|---|
| `POWER_OFF` | `POWER_ON` | Explicit command |
| `POWER_ON` | `POWER_OFF` | Zero terminal positions |
| `POWER_ON` | `AUTOTRADER_RUNNING` | Explicit command; risk authority available |
| `POWER_ON` | `TAKE_BREAK` | Every open position dispositioned |
| `AUTOTRADER_RUNNING` | `POWER_ON` | Stop request |
| `AUTOTRADER_RUNNING` | `POWER_OFF` | Zero terminal positions |
| `AUTOTRADER_RUNNING` | `TAKE_BREAK` | Every open position dispositioned |
| `TAKE_BREAK` | `POWER_ON` | Modal completed |
| `TAKE_BREAK` | `POWER_OFF` | Zero terminal positions |

Any other edge is illegal. `POWER_OFF` is refused while any row in `positions`
has `status <> 'CLOSED'`.

### 4.2 `TAKE_BREAK` dispositions

Every open position must receive exactly one immutable disposition:

| Disposition | Meaning |
|---|---|
| `EXIT_NOW` | Square off through the paper engine |
| `CONTINUE_AUTO_MANAGEMENT` | Keep under declared automatic rules |
| `TRANSFER_TO_MANUAL` | Remove from automatic decisions |

The modal cannot be dismissed while an open position is undisposed. Dispositions
are append-only and audited. Leaving break mode returns to `POWER_ON`; resuming
automatic trading is a separate transition.

**Phase boundary:** the current scaffold implements the four labels, legal edges,
audit and `POWER_OFF` guard. The disposition modal and its persistence are
`PENDING IMPLEMENTATION`.

---

## 5. INTRADAY LIFECYCLE

| IST | Event |
|---|---|
| 08:30–09:00 | Instrument-master sync; read-only auth check; cache warm-up |
| 09:15 | Open; evaluation may begin once 160 bars exist |
| 09:15–14:45 | Candidate entries permitted |
| 14:45 | Hard entry blackout; no new candidate evaluation |
| 15:15 | Terminal square-off of every open position |
| 15:20 | Assert `COUNT(status <> 'CLOSED') == 0` |
| 15:30 | Session close; ledger lock and daily seal |

A full session is 75 five-minute bars. Warm-up is 160 bars; a fresh database
returns `INSUFFICIENT_DATA` until the contract is met. It is never satisfied by
shortening a window. Zero overnight positions are permitted.

---

## 6. DATABASE ARCHITECTURE

### 6.1 Physical standard

| Concern | Standard |
|---|---|
| Engine | SQLite 3 |
| Journal | `PRAGMA journal_mode = WAL` |
| Durability | `PRAGMA synchronous = FULL` |
| Lock wait | `PRAGMA busy_timeout = 5000` |
| Foreign keys | `PRAGMA foreign_keys = ON` |
| Money | integer `*_paise`; no `REAL` |
| Time | ISO-8601 UTC |
| DDL source | `DATABASE_SCHEMA.md` (generated migration) |

The existing scaffold has a generic subset (`system_state`, `positions`,
`ledger_entries`, `constitutional_audit_log`, `system_logs`, `backups`). The
contract below is normative for the Phase 2 migration; it is not yet physical DDL.

### 6.2 Core table contracts

**`trades`** — one row per multi-leg paper trade.

| Column | Type | Rule |
|---|---|---|
| `trade_id` | TEXT | Primary key; idempotency key |
| `strategy_id` | TEXT | `STRAT-01`…`STRAT-20` |
| `regime_id` | TEXT | `REG-01`…`REG-06`, fixed at entry |
| `underlying_symbol` | TEXT | `NIFTY` / `BANKNIFTY` / `FINNIFTY` |
| `expiry` | TEXT | ISO date |
| `lots` | INTEGER | ≥ 1 |
| `status` | TEXT | `OPEN` / `CLOSED` / `MANUAL_CONTROL` |
| `entry_at` | TEXT | ISO-8601 UTC |
| `exit_at` | TEXT | ISO-8601 UTC; required when closed |
| `gross_pnl_paise` | INTEGER | Signed |
| `friction_paise` | INTEGER | Signed, ≥ 0 |
| `net_pnl_paise` | INTEGER | `gross - friction` |
| `plan_risk_paise` | INTEGER | Immutable at entry |
| `max_contractual_risk_paise` | INTEGER | Immutable `L_max` |
| `cost_model_version` | TEXT | Rate-table version |
| `exit_reason` | TEXT | SL / TP / TIME / EOD / MANUAL |

`status = 'CLOSED'` requires `exit_at`; entry-time risk fields are immutable.

**`positions`** — one row per leg.

| Column | Type | Rule |
|---|---|---|
| `position_id` | INTEGER | Primary key |
| `parent_trade_id` | TEXT | FK → `trades` |
| `leg_index` | INTEGER | 1…4 |
| `instrument_token` | INTEGER | Read-only instrument key |
| `tradingsymbol` | TEXT | Contract symbol |
| `side` | TEXT | `LONG` / `SHORT` |
| `option_type` | TEXT | `CE` / `PE` |
| `strike_paise` | INTEGER | Strike × 100 |
| `quantity` | INTEGER | ≥ 0 |
| `lot_size` | INTEGER | ≥ 1 |
| `entry_price_paise` | INTEGER | Fill price |
| `exit_price_paise` | INTEGER | Nullable |
| `status` | TEXT | `OPEN` / `PARTIALLY_CLOSED` / `CLOSED` / `MANUAL_CONTROL` |
| `stop_loss_paise` | INTEGER | Nullable |
| `target_price_paise` | INTEGER | Nullable |
| `mfe_paise` / `mae_paise` | INTEGER | Monitoring |
| `opened_at` / `closed_at` | TEXT | ISO-8601 UTC |

`status = 'CLOSED'` requires `closed_at`. The terminal predicate is universal:
`status <> 'CLOSED'`.

**`bucket_scores`** — exactly 120 rows, one per `(strategy, regime)`.

| Column | Type | Rule |
|---|---|---|
| `strategy_id` | TEXT | FK → strategy registry |
| `regime_id` | TEXT | `REG-01`…`REG-06` |
| `wins_counter` | INTEGER | `0..9` |
| `losses_counter` | INTEGER | `0..9` |
| `experience_score` | INTEGER | Unbounded signed |
| `total_promotions` | INTEGER | ≥ 0 |
| `total_demotions` | INTEGER | ≥ 0 |
| `updated_at` | TEXT | ISO-8601 UTC |

Primary key `(strategy_id, regime_id)`. There is no cross-bucket update path.

**`audit_log`** — append-only governance trail.

| Column | Type | Rule |
|---|---|---|
| `id` | INTEGER | Primary key |
| `created_at` | TEXT | ISO-8601 UTC |
| `rule_id` | TEXT | e.g. `LAW-3`, `RISK-4` |
| `subsystem` | TEXT | Component name |
| `event` | TEXT | State/verdict/refusal |
| `details_json` | TEXT | Structured evidence |

`UPDATE` and `DELETE` are rejected. The existing
`constitutional_audit_log` is the Phase 1 analogue.

### 6.3 Supporting tables

| Table | Purpose |
|---|---|
| `orders` | Per-leg paper order state machine |
| `score_events` | Immutable terminal trade outcome; unique `trade_id` |
| `risk_events` | Append-only risk verdicts and metrics |
| `ledger_entries` | Append-only integer-paise cash ledger |
| `instruments` | Daily read-only contract cache |
| `market_regime_history` | One row per evaluated closed bar |
| `system_state` | One row; PowerGate + shutdown marker |
| `system_logs` | Operational log sink |
| `backups` | Verified archive register |

### 6.4 Multi-leg atomicity

A parent trade and all its legs commit as one unit:

```text
BEGIN IMMEDIATE
  insert trade
  insert every order and position leg
  write entry ledger effect
  write risk/audit evidence
COMMIT
```

If any leg fails construction or fill validation, the whole trade rolls back.
No partial multi-leg structure is ever visible. `trade_id` is unique and
idempotent. Position status changes are guarded by SQLite triggers; invalid
transitions abort the transaction.

### 6.5 Database invariants

- `POWER_OFF` is blocked while a non-`CLOSED` position exists.
- `status = 'CLOSED'` requires a close timestamp.
- Entry risk fields (`max_contractual_risk_paise`, `plan_risk_paise`,
  entry price, regime) are immutable after insert.
- `audit_log`, `score_events` and `ledger_entries` reject update/delete.
- Financial columns are integer `*_paise`; no `REAL` column exists.
- `bucket_scores` is exactly 120 rows; counters stay in `0..9`.

---

## 7. FOUR-LAYER MATHEMATICAL MODEL

| Layer | Function | Coupling |
|---|---|---|
| 1 | Experience scorecard, 120 buckets | Receives closed outcomes only |
| 2 | Realized P&L, R-multiples, costs | Emits immutable closed outcome |
| 3 | Welford diagnostics, LCB | Read-only observation |
| 4 | Risk authorization | One-way veto into execution |

Layer 4 never reads Layer 1 score for permission. Layers 1–3 never mutate risk
limits. A risk verdict is recorded before any dependent order step.

---

## 8. LAYER 4 RISK SENTINEL

Every candidate must pass all seven gates simultaneously. One failure is a veto.

### 8.1 Checks and thresholds

1. **Daily portfolio net loss** — realized + unrealized must not breach
   `2,500,000` paise (₹25,000). Breach: veto, `DEFENSIVE_HALT`, no new entries
   for the rest of the day; manage existing positions.
2. **Trailing drawdown** — peak-to-current equity drawdown ≤ 10.0%. Breach:
   permanent halt until explicit owner re-authorization.
3. **Margin utilisation** — projected utilisation ≤ 80.0%; at least 20.0% cash
   buffer remains.
4. **Concurrent positions** — ≤ 8 portfolio; ≤ 2 per strategy. Live means
   `status <> 'CLOSED'`, including `MANUAL_CONTROL` and `PARTIALLY_CLOSED`.
5. **Net directional delta** — `|Σ Δ × qty / lot_size| ≤ 2.50` normalised lots
   per underlying, including the candidate. If an IV/delta solver fails, use the
   conservative proxy: deep ITM 0.90, ITM 0.70, ATM 0.50, OTM 0.30, deep OTM 0.10.
6. **Aggregate tail risk** — `Σ R_contract` per underlying ≤ 35.0% of total
   equity.
7. **Net vega and volatility breakers** — `|Σ ν × qty| ≤ ₹5,000` per 1.0% IV
   move. India VIX > +15.0% intraday or > 28.0 → halt. Five-minute ATR above its
   99th percentile of the 7-day distribution → suspend single-leg directional
   entries (`STRAT-01`, `STRAT-02`).

### 8.2 Fail-closed rule

Missing data, a failed solver, an indeterminate verdict or an unavailable
sentinel is a veto. The system never interprets absence of a veto as approval.

---

## 9. COST AND FRICTION ENGINE (ADR-004)

Let `turnover_buy` and `turnover_sell` be sums of integer-paise fill price ×
quantity. `W` is the strike width unit.

| Component | Formula |
|---|---|
| Brokerage | `2,000 paise × executed order legs` |
| STT (options premium) | `0.0010 × turnover_sell` (current baseline) |
| Exchange fee | `0.0003503 × (turnover_buy + turnover_sell)` |
| SEBI fee | `0.000001 × (turnover_buy + turnover_sell)` |
| Stamp duty | `0.00003 × turnover_buy` |
| GST | `0.18 × (brokerage + exchange + SEBI)` |
| Friction | sum of the six components |
| Slippage | applied once inside the fill, never a friction line |

Slippage per fill:

```text
slippage_paise = max(ceil(0.25 × bid_ask_spread_paise),
                     ceil(0.0020 × ltp_paise))
```

Rules:

- Each component is computed in decimal, rounded `ROUND_HALF_UP` to whole paise,
  then summed.
- `net_pnl_paise = gross_pnl_paise − friction_paise`.
- `cost_model_version` is stored on every order and position.
- Rates live in versioned configuration; a regulatory change creates a new
  version, never a silent in-place edit.
- Slippage is applied once, to the fill price. It is never added to both fill and
  friction.

---

## 10. REGIME WATERFALL

### 10.1 Six canonical regimes

| ID | Machine name | Short definition |
|---|---|---|
| `REG-01` | `STRONG_BULL_TREND` | ADX ≥ 25, price above EMA20, rising slope |
| `REG-02` | `STRONG_BEAR_TREND` | ADX ≥ 25, price below EMA20, falling slope |
| `REG-03` | `LOW_VOL_RANGEBOUND` | ADX < 20, ATR percentile < 35, flat MAs |
| `REG-04` | `HIGH_VOL_RANGEBOUND` | ADX < 20, ATR percentile > 65, choppy |
| `REG-05` | `VOLATILITY_EXPANSION_BREAKOUT` | BBW crosses p80 + volume + ATR surge |
| `REG-06` | `VOLATILITY_CONTRACTION_SQUEEZE` | Bands inside Keltner, BBW < p20, ATR falling |

### 10.2 Indicator contract (5-minute bars, ≤ 7 days)

| Construct | Definition |
|---|---|
| Bar | 5 minutes; 75 per session; ≤ 375 in the window |
| Warm-up | 160 bars; 20 ATR-percentile samples |
| EMA/SMA short | 20 bars |
| EMA/SMA long | 50 bars |
| ADX / ±DI / ATR / RSI | 14 bars, Wilder |
| Bollinger | 20 bars, 2.0σ |
| Keltner | EMA20 ± 1.5 × ATR20 |
| MACD | 12 / 26 / 9 |
| BBW percentile | most recent 150 bars |
| ATR percentile | 7-day 5-minute population; 0–100, ties lower |
| Session VWAP | anchored at 09:15 IST |
| Slope(EMA20) | `(EMA20[t] − EMA20[t−3]) / 3` |
| `ATR_surge` | `ATR14[t] > 1.5 × mean(ATR14 over 7d)` |
| `Vol_expansion` | `Volume[t] > 1.5 × SMA20(Volume)` |
| `ATR_contracting` | `ATR14[t] < ATR14[t−5]` |
| `Flat_MA` | `|EMA20[t] − EMA20[t−3]| / Close < 0.001` |

### 10.3 Waterfall (first true rule wins)

```text
G0 ADEQUACY
   feed latency ≤ 5.0s
   AND all required indicators finite
   AND bars_5m ≥ 160
   AND ATR percentile population ≥ 20
   -> otherwise INSUFFICIENT_DATA (no entries)

G1 REG-06
   UB < KC_upper AND LB > KC_lower
   AND BBW < BBW_p20
   AND ATR_contracting

G2 REG-05
   BBW[t] ≥ BBW_p80 AND BBW[t−1] < BBW_p80
   AND Vol_expansion
   AND ATR_surge

G3 REG-01
   ADX ≥ 25 AND (+DI − −DI) ≥ 7
   AND Close > EMA20 AND Slope(EMA20) > 0

G4 REG-02
   ADX ≥ 25 AND (−DI − +DI) ≥ 7
   AND Close < EMA20 AND Slope(EMA20) < 0

G5 REG-03
   ADX < 20 AND ATR_pct < 35 AND Flat_MA

G6 REG-04
   ADX < 20 AND ATR_pct > 65

G7 NO MATCH
   -> INSUFFICIENT_DATA (reason NO_REGIME_MATCH)
```

`ADX < 20` with `35 ≤ ATR_pct ≤ 65` is deliberately unclassified. No regime is
inferred from absence of data. Evaluation runs once per closed bar and is
idempotent per `(underlying, candle_open_at)`.

---

## 11. STRATEGY MATRIX — TWENTY DEFINED-RISK CONTRACTS

### 11.1 Universal invariants

1. Exactly the twenty contracts below exist. All others are unregistered.
2. Every structure is defined-risk. Naked short options are prohibited.
3. One width unit: `W = 100` points for NIFTY and `200` points for BANKNIFTY.
   FINNIFTY width and lot conventions remain open (see `OPEN_QUESTIONS.md`).
4. `L_max` is computed at construction, frozen in
   `max_contractual_risk_paise`, and never widened.
5. Universal sizing, replacing conflicting per-strategy lot hints:

   ```text
   lots = floor( min(0.02 × equity, 75,000 INR) / L_max )
   ```

   Minimum one lot is permitted only when that lot's `L_max` fits the cap.
6. Entry is permitted only 09:15–14:45 IST. Every position is flat by 15:15.
7. Indicators use only the canonical parameters in §10.2.
8. Regime eligibility is exactly the listed set; every other regime is ineligible.
9. A trade is attributed to its entry regime forever.

### 11.2 Contract register

| ID | Structure | Eligible regimes | `L_max` |
|---|---|---|---|
| 01 | Long ATM call | 01, 05 | `premium + F` |
| 02 | Long ATM/slight-OTM put | 02, 05 | `premium + F` |
| 03 | Long ATM call + short OTM call, 1W | 01, 05 | `D + F` |
| 04 | Long ATM put + short OTM put, 1W | 02, 05 | `D + F` |
| 05 | Short OTM put + long far-OTM put, 1W | 01, 03 | `W × lot − C + F` |
| 06 | Short OTM call + long far-OTM call, 1W | 02, 03 | `W × lot − C + F` |
| 07 | Iron condor, 2W per side | 03, 06 | `2W × lot − C + F` |
| 08 | Iron butterfly, 1W wings | 03, 06 | `W × lot − C + F` |
| 09 | Long ATM straddle | 05 | `premium_call + premium_put + F` |
| 10 | Long 25Δ strangle | 05 | `premium_call + premium_put + F` |
| 11 | Broken-wing call fly, 1×2×1 | 03, 06 | `W × lot − C + F` |
| 12 | Long slight-OTM call, Δ 0.30–0.40 | 01 | `premium + F` |
| 13 | Long ATM put | 02 | `premium + F` |
| 14 | Calendar/diagonal, near vs next week | 03 | `D + F` |
| 15 | Long deep-ITM 0DTE, Δ 0.70–0.80 | 01, 02, 05 | `premium + F` |
| 16 | OTM debit vertical, ATM+1 to ATM+3 | 05 | `D + F` |
| 17 | 1×2 put backspread | 02, 05 | `3W × lot − C + F` |
| 18 | 1×2 call backspread | 01, 05 | `3W × lot − C + F` |
| 19 | Long butterfly at SMA20 ± 1W | 04 | `D + F` |
| 20 | Long ATM option, 09:15–09:30 only | 01, 02 | `premium + F` |

### 11.3 Exact entry / exit contracts

**STRAT-01 — Bull Momentum Long Call**

- Structure: long ATM call (Δ 0.45–0.55).
- Entry: `REG-01` or `REG-05`; `Close > EMA9 > EMA20`; Supertrend (10, 2)
  bullish; volume > 1.5 × SMA20(volume); `RSI14 ∈ [60, 75]`.
- Exit: stop at −20% premium or below the preceding 5-minute swing low; target
  +35% premium; trail activates at +20%; exit on a 5-minute close below EMA20
  or `RSI14 > 80`.

**STRAT-02 — Bear Momentum Long Put**

- Structure: long ATM or one-strike-OTM put.
- Entry: `REG-02` or `REG-05`; `Close < EMA9 < EMA20`; Supertrend bearish;
  volume > 1.5 × SMA20; `RSI14 ∈ [25, 40]`.
- Exit: stop at −20% premium or above the preceding swing high; target +40%;
  trail at +25%; exit on a 5-minute close above EMA20 or `RSI14 < 20`.

**STRAT-03 — Bull Call Debit Spread**

- Structure: long ATM call, short OTM call at exactly 1W.
- Entry: `REG-01` or `REG-05`; `Close > EMA20 > EMA50`; MACD line > signal with
  positive histogram; net debit ≤ 45% of width.
- Exit: take profit at 50% of maximum theoretical profit
  (`W − debit`); stop at 40% of debit paid; MACD bearish crossover on 15 minutes.

**STRAT-04 — Bear Put Debit Spread**

- Structure: long ATM put, short OTM put at exactly 1W.
- Entry: `REG-02` or `REG-05`; `Close < EMA20 < EMA50`; MACD line < signal with
  negative histogram; net debit ≤ 45% of width.
- Exit: take profit at 50% of maximum theoretical profit; stop at 40% of debit;
  MACD bullish crossover on 15 minutes.

**STRAT-05 — Bull Put Credit Spread**

- Structure: short OTM put (Δ ≈ −0.20), long far-OTM put (Δ ≈ −0.05), 1W.
- Entry: `REG-01` or `REG-03`; bounce from S1 or lower Bollinger Band; RSI14
  hooks from below 45 to above 50; credit ≥ 25% of width.
- Exit: capture 70% of credit; stop when spread value reaches 2.5× credit
  (loss = 1.5× credit); exit if underlying breaks the short strike.

**STRAT-06 — Bear Call Credit Spread**

- Structure: short OTM call (Δ ≈ +0.20), long far-OTM call (Δ ≈ +0.05), 1W.
- Entry: `REG-02` or `REG-03`; rejection at R1 or upper Bollinger Band; RSI14
  turns down from above 55; credit ≥ 25% of width.
- Exit: capture 70% of credit; stop at 2.5× credit value; exit above the short
  strike.

**STRAT-07 — Market Neutral Iron Condor**

- Structure: short 15Δ put, long 5Δ put, short 15Δ call, long 5Δ call; 2W each side.
- Entry: `REG-03` or `REG-06`; 15-minute `ADX14 < 18`; range < 1.0% for ≥ 6
  hours; combined credit ≥ 30% of one wing width.
- Exit: 60% of credit captured; stop at 100% of credit; exit on either short-strike
  breach.

**STRAT-08 — Pinned ATM Iron Butterfly**

- Structure: short ATM call + short ATM put, long OTM call + long OTM put; 1W wings.
- Entry: `REG-03` or `REG-06`; spot within ±0.15% of the highest combined OI
  strike; `ADX14 < 15`; credit ≥ 60% of wing width.
- Exit: +40% of credit; stop at −40% of credit; exit if spot drifts > 0.5% from
  the center strike.

**STRAT-09 — Long Straddle Volatility Breakout**

- Structure: long ATM call + long ATM put, same strike and expiry.
- Entry: `REG-05`; BBW in the lowest 10th percentile over the prior 3 hours;
  5-minute close outside the Bollinger Band with volume > 2.0 × SMA20.
- Exit: +30% of combined premium; stop at −18%; 90-minute time stop without
  continuation.

**STRAT-10 — Long Strangle Volatility Breakout**

- Structure: long 25Δ OTM call + long 25Δ OTM put.
- Entry: `REG-05`; 7-day RV above its 85th percentile; break of the 1-day high
  or low with expanding ATR.
- Exit: +40% of premium; stop at −25%; 2-hour stall inside the prior range.

**STRAT-11 — Broken-Wing Butterfly (Skewed Call Fly)**

- Structure: same expiry, `K1 < K2 < K3`, with `K1→K2 = 1W` and `K2→K3 = 2W`;
  buy 1 call K1, sell 2 calls K2, buy 1 call K3. No naked leg.
- Entry: `REG-03` or `REG-06`; spot within ±0.25% of K2; `BBW < BBW_p20` and
  `ADX14 < 25`; net credit ≥ 0; modelled `L_max ≤ 2%` of equity.
- Exit: 60% of maximum theoretical profit; structural stop at
  `L_max = W − credit`; rejected if `L_max ≤ 0`; terminal 15:15.

**STRAT-12 — VWAP Pullback Long Call**

- Structure: long slight-OTM call (Δ 0.30–0.40).
- Entry: `REG-01`; above VWAP through the morning; pullback to VWAP ±0.1%;
  bullish reversal candle; `RSI14 ≥ 45`.
- Exit: −20% premium or a close below VWAP by > 0.25%; target +35%; prior swing
  high rejection also exits.

**STRAT-13 — VWAP Rejection Long Put**

- Structure: long ATM put.
- Entry: `REG-02`; below VWAP; rally to VWAP ±0.1% with a bearish reversal
  candle; `RSI14 ≤ 55`.
- Exit: −20% premium or a close above VWAP by > 0.25%; target +35%; prior swing
  low rejection also exits.

**STRAT-14 — Diagonal / Calendar Spread**

- Structure: short near-week ATM call, long next-week ATM/slight-OTM call.
- Entry: `REG-03`; near DTE ≤ 2, far DTE ≥ 7; spot within 0.25% of the strike;
  near-week IV ≥ far-week IV.
- Exit: +25% of net debit; stop at −20%; close by 14:30 on near-week expiry.

**STRAT-15 — Expiry-Day 0DTE Gamma Scalp**

- Structure: long deep-ITM call or put (Δ 0.70–0.80), expiring today.
- Entry: expiry day, 13:15–14:30 IST; `REG-01`, `REG-02` or `REG-05`; breakout
  from the afternoon range with a volume spike.
- Exit: +50% premium; stop at −25%; hard 25-minute time stop; trail to breakeven
  at +25%.

**STRAT-16 — Bollinger Squeeze Breakout Debit Spread**

- Structure: long call at ATM+1W, short call at ATM+3W (mirror for puts).
- Entry: `REG-05`; bands inside Keltner for ≥ 12 periods; 15-minute close outside
  the band with expanding bandwidth.
- Exit: +45% of maximum potential profit; stop at −35% of debit; exit if price
  re-enters the bands on a 15-minute close.

**STRAT-17 — Ratio Put Backspread**

- Structure: short 1× ATM put, long 2× OTM put at Δ ≈ −0.30.
- Entry: `REG-02` or `REG-05`; 7-day RV > 80th percentile; break of 3-day
  support with heavy volume; net credit or debit < 0.1W.
- Exit: +60% ROI on committed capital; stop if underlying rallies above the short
  strike or moves 1.0% against the position; exit on sharp IV collapse.

**STRAT-18 — Ratio Call Backspread**

- Structure: short 1× ATM call, long 2× OTM call at Δ ≈ +0.30.
- Entry: `REG-01` or `REG-05`; break of 3-day resistance with volume >
  2.0 × SMA20(volume); net credit or near-zero debit.
- Exit: +60% ROI on committed capital; stop if underlying falls below the short
  strike or reverses 1.0%; exit on `RSI14 > 85` exhaustion.

**STRAT-19 — Extreme Band Reversion Butterfly**

- Structure: long call butterfly centered at SMA20 when oversold below −2.5σ;
  long put butterfly centered at SMA20 when overbought above +2.5σ; ±1W wings.
- Entry: `REG-04`; candle wick outside 2.5σ and close back inside 2.0σ; RSI
  divergence against price.
- Exit: price reaches SMA20; +35% profit; stop at −30% of planned risk.

**STRAT-20 — Multi-Tranche Trailing Scalp**

- Structure: long ATM call or put in the opening direction, 09:15–09:30 only.
- Entry: `REG-01` or `REG-02`; 1-minute Supertrend flip with tick surge >
  3× baseline; high-volume 1-minute confirmation. The baseline definition is
  open in `OPEN_QUESTIONS.md`.
- Exit: first 50% at +15% premium; second 50% trails a 1-minute Chandelier stop
  at 2 × ATR14; hard stop at −12% initial premium.

### 11.4 Corrections applied to the predecessor catalogue

- Eligibility is the single set listed above. Contradictory “applicable” and
  “ineligible” fields were removed.
- The broken-wing fly uses the standard 1W / 2W wing ratio, matching its
  `L_max = W − credit`; the 2/6-interval variant was inconsistent with that bound.
- `STRAT-16` targets 45% of maximum profit, not 45% of width.
- Per-strategy lot hints were replaced by the single universal sizing formula.
- `STRAT-15` eligibility is `REG-01/02/05`, matching its entry contract.

---

## 12. TELEMETRY AND OBSERVABILITY

- `POWER_OFF`: on-demand `/api/snapshot` only; no SSE, no polling, no timers.
- `POWER_ON` / `AUTOTRADER_RUNNING`: SSE stream for state, positions, risk and
  ledger changes; no client polling.
- `TAKE_BREAK`: modal state is pushed; no background scan.
- Every state transition, risk verdict, refusal and trade close writes an audit
  row.
- Backups: atomic SHA-256 zip, WAL checkpoint, no `.env`.

---

## 13. PHASE BOUNDARY

| Component | Status |
|---|---|
| Web shell, port 6262, PowerGate frame, SQLite harness | Implemented |
| Governance hashes, mirrors, CI, backups | Implemented |
| TAKE_BREAK disposition modal | PENDING IMPLEMENTATION |
| Instrument master, tick ingestion | PENDING |
| Regime classifier, 20 strategy evaluators | PENDING |
| Layer 4 sentinel | PENDING |
| Cost/friction engine | PENDING |
| Multi-leg paper execution | PENDING |
| Physical ledger migration (`trades`, `bucket_scores`, `audit_log`) | PENDING |
| Live order routing / backtesting | PROHIBITED |

No pending component may be implemented with an invented threshold. Resolve
`OPEN_QUESTIONS.md` first.
