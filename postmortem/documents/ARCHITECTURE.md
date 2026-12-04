# SANDWICH — ARCHITECTURE

**Document ID:** `DOC-SW-ARCH-001`  
**Version:** `3.3.0-LOCKED`  
**Status:** `PERMANENT — CRYPTO OPTIONS FREEZE`  
**Phase:** `0.2.0-INIT`

This document fixes the Delta Exchange India gateway, 24/7 lifecycle, PowerGate,
persistence, risk, fees, regimes and the twenty BTC/ETH strategy contracts.
The normative math is frozen in `LEARNING_ENGINE.md`, `RISK_MANAGEMENT.md` and
`MARKET_REGIMES.md`; this document is the implementation blueprint.

> Runtime implementation of ingestion, evaluation, risk and execution is Phase 2.
> Phase 1 remains the governed scaffold: loopback port 6262, SQLite harness,
> PowerGate and governance gates only. No live trading code is added here.

---

## 1. RESOLVED ARCHITECTURAL VECTORS

| Vector | Resolution |
|---|---|
| Exchange | Delta Exchange India |
| REST | `https://api.india.delta.exchange` |
| WebSocket | `wss://socket.india.delta.exchange` |
| Access | Public, read-only only |
| Underlyings | BTC, ETH |
| Instruments | European cash-settled Calls/Puts; perpetual futures for reference/hedge |
| Settlement | USDT or INR as supported by the contract |
| Trading calendar | 24/7/365 |
| Synthetic epoch | 00:00 UTC daily |
| Contract settlement | The instrument's published expiry (BTC/ETH 12:00 UTC at ratification) |
| Funding | 00:00 / 08:00 / 16:00 UTC |
| Strategy matrix | Exactly 20 strategies × 6 regimes = 120 buckets |
| Memory | 7 calendar days; ≤ 2,016 five-minute bars |
| Warm-up | 160 bars |
| Money | paise / micro-USDT / satoshi; no floats |
| Runtime | Python 3.11+ (ADR-001); `127.0.0.1:6262` |
| Telemetry | On-demand in `POWER_OFF`; SSE when live (ADR-002) |

No legacy fiat venue, session, statutory schedule or contract width is carried.

---

## 2. GATEWAY TOPOLOGY

```text
                  Delta Exchange India
        REST  https://api.india.delta.exchange
        WS    wss://socket.india.delta.exchange
                       │ public only
                       ▼
              ┌─────────────────────┐
              │ Ingestion Gateway   │
              │ L2 / trades / mark  │
              │ OI / funding / specs│
              └─────────┬───────────┘
                        │ normalized ticks + closed bars
                        ▼
              ┌─────────────────────┐
              │ Regime Classifier   │
              │ G0–G7 waterfall     │
              └─────────┬───────────┘
                        │ one regime or INSUFFICIENT_DATA
                        ▼
              ┌─────────────────────┐
              │ Strategy Evaluators │
              │ exactly 20          │
              └─────────┬───────────┘
                        │ candidate intents
                        ▼
              ┌─────────────────────┐
              │ Layer 4 Sentinel    │ out-of-band
              │ unconditional veto  │
              └─────────┬───────────┘
                        │ approve / veto
                        ▼
              ┌─────────────────────┐
              │ Paper Execution     │
              │ atomic multi-leg    │
              └─────────┬───────────┘
                        │
                        ▼
              ┌─────────────────────┐
              │ SQLite WAL + FULL   │
              │ integer ledger      │
              └─────────────────────┘
```

The Web Server on port 6262 is the only local listener. It reads state and writes
operator commands; it does not bypass the State Sentinel.

### 2.1 Gateway rules

1. Only public endpoints may be bound. No private execution, deposit or
   withdrawal route may exist.
2. API keys with trading or transfer privileges are prohibited. If a forbidden
   credential is detected, boot fails closed.
3. The public WebSocket feeds L2 book, public trades, mark price, index price,
   open interest and funding.
4. REST supplies instrument specifications, candles and reference data.
5. A stale, fragmented or out-of-order feed is a data-quality event; it never
   becomes a synthetic bar.

---

## 3. PROCESS AND CONCURRENCY MODEL

**ADR-001:** Python 3.11+ single process.

- one `asyncio` loop for public WebSocket/REST I/O and lifecycle timers;
- one bounded evaluator worker for regime and strategy computation;
- one SQLite writer path; no shared write connection across threads;
- no second server, no bundled web framework requirement;
- no private-key client and no execution SDK.

`POWER_OFF` owns no loop tasks, no sockets and no workers. The listener blocks on
`accept`; there is no keep-alive bus, reconnect loop or scheduler in that state.

Telemetry follows **ADR-002**: on-demand snapshot in `POWER_OFF`; SSE only while
`POWER_ON` or `AUTOTRADER_RUNNING`; no client polling.

---

## 4. FOUR-TIER POWERGATE

| State | Dashboard | Workers | Sockets | Entries |
|---|---|---|---|---|
| `POWER_OFF` | Read-only except explicit `POWER_ON` | None | None | None |
| `POWER_ON` | Controls + telemetry | Ingestion init only | Public only | Paused |
| `AUTOTRADER_RUNNING` | Controls + live telemetry | Evaluation permitted | Public only | Active paper |
| `TAKE_BREAK` | Mandatory disposition modal | Scanning paused | Management only | Paused |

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
has `status <> 'CLOSED'`. The guard exists in application logic and in
`trg_power_off_guard`; neither may be weakened.

**Boot and external `POWER_ON` are auto-start.** After either one, the engine
immediately transitions `POWER_ON -> AUTOTRADER_RUNNING` with an audited
`auto_start` note. `POWER_ON` is therefore a transient step, never an idle
operating mode: the autotrader is on whenever the application is powered. The
dashboard exposes only `AUTOTRADER ON` and `TAKE_BREAK`; stopping the application
is a PowerStation command, because `POWER_OFF` must also tear down sockets and
workers and is refused with open positions.

### 4.2 `TAKE_BREAK` dispositions

Each open position requires exactly one immutable disposition:

| Disposition | Meaning |
|---|---|
| `EXIT_NOW` | Square off through the paper engine |
| `CONTINUE_AUTO_MANAGEMENT` | Keep under declared automatic rules |
| `TRANSFER_TO_MANUAL` | Remove from automatic decisions |

The modal cannot close while an open position is undisposed. Dispositions are
append-only and audited. Leaving break mode returns to `POWER_ON`.

**Phase boundary:** the scaffold implements the four labels, legal edges, audit
and `POWER_OFF` guard. The disposition modal and persistence are
`PENDING IMPLEMENTATION`.

---

## 5. 24/7 SESSION AND SETTLEMENT MODEL

```text
Continuous trading ──────────────────────────────────────────────►
  │ 00:00 UTC epoch open (05:30 IST)
  │      ledger seal, risk-day reset, daily report
  │
  │ 12:00 UTC BTC/ETH option settlement (17:30 IST)
  │      expiring options settle/close; no expired contract carried
  │
  │ 16:00 UTC funding
  │
  │ next 00:00 UTC epoch
  ▼
```

Rules:

1. No daily market open, close, entry blackout or forced liquidation.
2. The synthetic accounting epoch is 00:00 UTC daily.
3. Contract settlement follows each instrument's published expiry
   (BTC/ETH 12:00 UTC at ratification).
4. Perpetual funding accrues at 00:00, 08:00 and 16:00 UTC.
5. Multi-day holds are permitted. Options settle at expiry; perps do not expire.
6. An expired contract may never remain open.
7. `POWER_OFF` still refuses while any position is non-`CLOSED`.

The operational hunting target is **50 paper trades per synthetic epoch**, a
ceiling strictly subordinate to Layer 4. No forced or synthetic trade is
permitted.

Maximum holding horizon by family is frozen in `RISK_MANAGEMENT.md`:

| Family | Maximum hold |
|---|---|
| Scalp | 30 minutes |
| Momentum | 4 hours |
| Directional spread | 8 hours |
| Range / theta | 12 hours |
| Volatility event | 4 hours |
| Calendar | 72 hours or near-expiry settlement |

All non-calendar families exit by `min(family cap, expiry − 15 minutes)`.

A full-day bar count is 288 five-minute bars. The seven-day ceiling is 2,016
bars; 160 bars is the warm-up, not a session boundary.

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
| Money | integer atomic units; no `REAL` |
| Time | ISO-8601 UTC |
| DDL source | `DATABASE_SCHEMA.md` (generated migration) |

### 6.2 Integer scales

| Denomination | Suffix | Scale |
|---|---|---|
| INR settlement | `_paise` | 1 INR = 100 |
| USDT settlement | `_micro_usdt` | 1 USDT = 1,000,000 |
| BTC base quantity | `_satoshi` | 1 BTC = 100,000,000 |

`funding_rate_e8` stores `rate × 10^8`. It is a rate, not money. No settlement row
mixes currencies without an explicit conversion record.

### 6.3 Core table contracts

**`system_state`** — one row: PowerGate state, epoch/settlement/funding markers,
boot and shutdown timestamps.

**`instruments`** — validated public contract cache.

| Column | Type | Rule |
|---|---|---|
| `instrument_symbol` | TEXT | Primary key; e.g. `C-BTC-90000-261120` |
| `underlying` | TEXT | `BTC` / `ETH` |
| `instrument_type` | TEXT | `CALL` / `PUT` / `PERP` |
| `settlement_currency` | TEXT | `USDT` / `INR` |
| `tick_size_micro_usdt` | INTEGER | > 0 |
| `strike_price_micro_usdt` | INTEGER | Required for options |
| `lot_size` | INTEGER | > 0 |
| `contract_multiplier` | INTEGER | > 0 |
| `expiry_at` | TEXT | Null for perpetuals |
| `is_active` | INTEGER | 0 / 1 |
| `synced_at` | TEXT | ISO-8601 UTC |

**`positions`** — one row per leg; the PowerGate terminal predicate uses `status`.

Key crypto fields: `instrument_symbol`, `underlying`, `instrument_type`,
`settlement_currency`, `strike_price_micro_usdt`, `contract_multiplier`,
`lot_size`, `btc_quantity_satoshi`, `entry_price_micro_usdt`,
`exit_price_micro_usdt`, `premium_micro_usdt`, `fees_micro_usdt`,
`funding_micro_usdt`, `pnl_micro_usdt`, and the corresponding INR `_paise`
fields. A row declares one settlement currency; the wrong-scale columns are null.

**`funding_rates`** — one row per instrument and funding timestamp.

Columns: `instrument_symbol`, `funding_at`, `funding_rate_e8`,
`mark_price_micro_usdt`, `index_price_micro_usdt`, `recorded_at`; unique
`(instrument_symbol, funding_at)`.

**`ledger_entries`** — append-only cash ledger. `currency` is `USDT` or `INR`;
exactly one of the `_micro_usdt` or `_paise` pairs is populated.

**`constitutional_audit_log` / `audit_log`** — append-only state, verdict,
refusal and settlement evidence.

**`system_logs`** — operational log sink.

**`backups`** — verified archive register.

### 6.4 Multi-leg atomicity

One parent trade and all its legs commit in one transaction:

```text
BEGIN IMMEDIATE
  insert trade header
  insert every order and position leg
  apply premium, fee, funding and cash effects
  write risk/audit evidence
COMMIT
```

If any leg fails validation, the whole bundle rolls back. No partial structure is
visible. `trade_id` is unique and idempotent. Position transitions are guarded.

### 6.5 Invariants

- `POWER_OFF` blocked while any non-`CLOSED` position exists.
- `CLOSED` requires a close timestamp.
- Entry-time risk fields are immutable after insert.
- Audit, score and ledger tables reject update/delete.
- No `REAL` column; every monetary/asset column is integer with a declared scale.
- `bucket_scores` has exactly 120 rows; counters stay in `0..9`.
- `(instrument_symbol, candle_open_at)` is unique for regime evaluation.

---

## 7. LAYERED MATHEMATICAL MODEL

| Layer | Function | Coupling |
|---|---|---|
| 1 | Experience scorecard, 120 buckets | Closed outcomes only |
| 2 | Realized P&L, R-multiples, fees, funding | Emits immutable closed outcome |
| 3 | Welford diagnostics, confidence bound | Read-only observation |
| 4 | Risk authorization | One-way veto into execution |

Layer 4 never reads Layer 1 for permission. Layers 1–3 never mutate risk limits.
A risk verdict is recorded before dependent execution.

Candidate eligibility is structural: the strategies whose frozen
`eligible_regimes` contains the classified regime. A candidate additionally
requires a match from its frozen technical trigger set against the synchronized
closed-bar `MarketView` for its own underlying. Dispatch order is deterministic
(registry order, then
underlying). Experience score, win rate, R-multiple, sample count, variance and
LCB are observational only; they never add, remove, reorder or suppress a
candidate. Negative scores never retire a strategy. ADR-011 removed statistical
tiering; ADR-012 restored the R-multiple classifier.

Closed-trade learning is wired into settlement: `matcher.settle_parent` closes
every leg, computes net realized P&L after all costs, derives the post-cost
R-multiple, updates the entry `(strategy, regime)` bucket and appends one
`score_events` row in the same transaction.

Warm-up hydration runs on `POWER_ON` through the public REST adapter: seven
calendar days of BTC/ETH five-minute candles, capped at 2,016 bars, with a
retry on the next sweeper tick. A failed fetch leaves the classifier in
`INSUFFICIENT_DATA`; no private credential is used.

---

## 8. LAYER 4 CRYPTO RISK SENTINEL

Every candidate must pass every gate. One failure is a veto.

1. **Daily net loss** — realized + unrealized + accrued funding must not breach
   5.0% of start-of-epoch equity. Breach: veto, defensive halt for the epoch.
2. **Trailing drawdown** — peak-to-current equity ≤ 10.0%. Breach: permanent halt
   until owner re-authorization.
3. **Margin utilisation** — projected ≤ 80.0%; at least 20.0% buffer remains.
4. **Concurrent positions** — ≤ 8 portfolio; ≤ 2 per strategy. Live means
   `status <> 'CLOSED'`.
5. **Net directional delta** — `|Σ delta × qty × contract_multiplier| ≤ 2.50`
   normalised contracts per underlying, including the candidate and any perp
   hedge.
6. **Aggregate tail risk** — `Σ R_contract` per underlying ≤ 35.0% of equity.
7. **Vega and oracle integrity**:
   - veto if `|net vega|` exceeds `5,000,000` micro-USDT per 1.0 vol point;
     an unset cap is `FAIL-CLOSED`;
   - veto if absolute mark/index divergence exceeds 1.0%;
   - veto if mark or index is stale beyond 5 seconds;
   - no non-crypto volatility index is used;
   - funding accrual is included in equity before the check.

A missing, failed or indeterminate verdict is a veto. A perp hedge counts toward
delta, tail risk and margin; it is not exempt exposure.

---

## 9. FEES, TAXES, FUNDING AND SLIPPAGE

### 9.1 Charges

```text
friction_atomic = exchange_fee
                + gst
                + tds
```

| Component | Formula / source |
|---|---|
| Exchange fee (options) | Taker `min(0.0003 × notional_underlying, 0.10 × option_premium)`; Tier 1 maker same; tier 2 `0.0002` only by explicit schedule |
| GST | 18.0% of applicable exchange/brokerage fees |
| TDS (Section 194S) | 1% reserve on gross positive transfer settlement; out-of-band, excluded from margin; net capital post-TDS |
| VDA 30% | reporting provision on gross positive paper P&L; not silently deducted |
| Funding | not a fee; accrued at 00/08/16 UTC into P&L |

Taker fee, GST and TDS reserve use integer ceiling division; funding uses
`ROUND_HALF_UP`. `cost_model_version` is stored on every order, position and
trade.

### 9.2 Slippage

Slippage is applied once, inside the fill price:

```text
slippage_atomic = max(
    ceil((ask_atomic − bid_atomic) / 2),
    abs(VWAP_atomic(Q) − top_atomic),
    ceil(0.0020 × ltp_atomic)
)
```

`VWAP_atomic(Q)` walks the resting L2 side up to quantity `Q`. If resting depth
is below `Q`, the unfilled quantity is priced at the worst observed level plus
one `illiquidity_step_bps_e8` step (20 bps baseline). The floor is 20 bps of LTP.
The maximum is applied once; it is never added to the friction line.

### 9.3 Funding

At each funding timestamp:

```text
funding_atomic = round(notional_atomic × funding_rate_e8 / 10^8)
```

The sign follows the position side and the venue's funding convention. Funding is
accrued into the position and ledger before risk equity is evaluated.

---

## 10. REGIME WATERFALL — CRYPTO CALIBRATION

### 10.1 Six canonical regimes

| ID | Machine name | Short definition |
|---|---|---|
| `REG-01` | `STRONG_BULL_TREND` | ADX ≥ 25, close above EMA20, rising slope |
| `REG-02` | `STRONG_BEAR_TREND` | ADX ≥ 25, close below EMA20, falling slope |
| `REG-03` | `LOW_VOL_RANGEBOUND` | ADX < 20, ATR percentile < 35, flat MA |
| `REG-04` | `HIGH_VOL_RANGEBOUND` | ADX < 20, ATR percentile > 65, choppy |
| `REG-05` | `VOLATILITY_EXPANSION_BREAKOUT` | BBW crosses p80 + volume + ATR surge |
| `REG-06` | `VOLATILITY_CONTRACTION_SQUEEZE` | Bands inside Keltner, BBW < p20, ATR falling |

Thresholds are percentile or relative, so they self-calibrate to BTC/ETH's own
seven-day distribution. No non-crypto volatility index is used.

### 10.2 Indicator contract

| Construct | Definition |
|---|---|
| Bar | 5 minutes; 288 per day; ≤ 2,016 in the seven-day window |
| Warm-up | 160 consecutive bars; 20 ATR-percentile samples |
| EMA/SMA short | 20 bars |
| EMA/SMA long | 50 bars |
| ADX / ±DI / ATR / RSI | 14 bars, Wilder |
| Bollinger | 20 bars, 2.0σ |
| Keltner | EMA20 ± 1.5 × ATR20 |
| MACD | 12 / 26 / 9 |
| BBW percentile | most recent 150 bars |
| ATR percentile | seven-day 5-minute population; 0–100, ties lower |
| Epoch VWAP | anchored at 00:00 UTC |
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

`ADX < 20` with `35 ≤ ATR_pct ≤ 65` is deliberately unclassified. Evaluation is
once per closed bar and idempotent per `(instrument_symbol, candle_open_at)`.

---

## 11. STRATEGY MATRIX — TWENTY BTC/ETH DEFINED-RISK CONTRACTS

### 11.1 Universal invariants

1. Exactly twenty contracts exist. All others are unregistered.
2. Every structure is defined-risk. Naked short options are prohibited.
3. `W` is the strike-width unit read from the instrument's metadata. No fixed
   point value is hard-coded for BTC or ETH.
4. `L_max` is computed at construction in the settlement atomic unit, frozen in
   `max_contractual_risk_atomic`, and never widened.
5. Sizing is locked at **one baseline contract** per parent trade. Neither Layer 3
   diagnostics nor score, vega or regime state may increase or decrease it.
6. Perpetual futures may be used only as a delta hedge or reference. They count
   toward all risk limits and cannot be a standalone strategy.
7. Indicators use only the canonical parameters in §10.2.
8. Regime eligibility is exactly the listed set; every other regime is
   ineligible.
9. A trade is attributed to its entry regime forever.
10. Positions obey the family maximum holding horizon in `RISK_MANAGEMENT.md`.
    Calendar structures may run to near-expiry settlement; all other families
    exit by `min(family cap, expiry − 15 minutes)`. No blanket daily close is
    implied.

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
| 14 | Calendar/diagonal, near vs far expiry | 03 | `D + F` |
| 15 | Long deep-ITM expiry-day option, Δ 0.70–0.80 | 01, 02, 05 | `premium + F` |
| 16 | OTM debit vertical, ATM+1 to ATM+3 | 05 | `D + F` |
| 17 | 1×2 put backspread | 02, 05 | `3W × lot − C + F` |
| 18 | 1×2 call backspread | 01, 05 | `3W × lot − C + F` |
| 19 | Long butterfly at epoch SMA20 ± 1W | 04 | `D + F` |
| 20 | Long ATM option, epoch open 00:00–00:30 UTC | 01, 02 | `premium + F` |

### 11.3 Exact entry / exit contracts

**STRAT-01 — Bull Momentum Long Call**

- Structure: long ATM call (Δ 0.45–0.55).
- Entry: `REG-01` or `REG-05`; `Close > EMA9 > EMA20`; Supertrend (10, 2)
  bullish; volume > 1.5 × SMA20(volume); `RSI14 ∈ [60, 75]`.
- Exit: stop at −20% premium or below the preceding 5-minute swing low; target
  +35% premium; trail at +20%; exit on a 5-minute close below EMA20 or
  `RSI14 > 80`.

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
- Exit: 50% of maximum theoretical profit (`W − debit`); stop at 40% of debit;
  MACD bearish crossover on 15 minutes.

**STRAT-04 — Bear Put Debit Spread**

- Structure: long ATM put, short OTM put at exactly 1W.
- Entry: `REG-02` or `REG-05`; `Close < EMA20 < EMA50`; MACD line < signal with
  negative histogram; net debit ≤ 45% of width.
- Exit: 50% of maximum theoretical profit; stop at 40% of debit; MACD bullish
  crossover on 15 minutes.

**STRAT-05 — Bull Put Credit Spread**

- Structure: short OTM put (Δ ≈ −0.20), long far-OTM put (Δ ≈ −0.05), 1W.
- Entry: `REG-01` or `REG-03`; bounce from S1 or lower Bollinger Band; RSI14
  hooks from below 45 to above 50; credit ≥ 25% of width.
- Exit: capture 70% of credit; stop when spread value reaches 2.5× credit;
  exit if the underlying breaks the short strike.

**STRAT-06 — Bear Call Credit Spread**

- Structure: short OTM call (Δ ≈ +0.20), long far-OTM call (Δ ≈ +0.05), 1W.
- Entry: `REG-02` or `REG-03`; rejection at R1 or upper Bollinger Band; RSI14
  turns down from above 55; credit ≥ 25% of width.
- Exit: capture 70% of credit; stop at 2.5× credit value; exit above the short
  strike.

**STRAT-07 — Market Neutral Iron Condor**

- Structure: short 15Δ put, long 5Δ put, short 15Δ call, long 5Δ call; 2W each
  side.
- Entry: `REG-03` or `REG-06`; 15-minute `ADX14 < 18`; range < 1.0% for ≥ 6
  hours; combined credit ≥ 30% of one wing width.
- Exit: 60% of credit captured; stop at 100% of credit; exit on either short
  strike breach.

**STRAT-08 — Pinned ATM Iron Butterfly**

- Structure: short ATM call + short ATM put, long OTM call + long OTM put; 1W
  wings.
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

- Structure: same expiry, `K1 < K2 < K3`, `K1→K2 = 1W`, `K2→K3 = 2W`; buy 1
  call K1, sell 2 calls K2, buy 1 call K3. No naked leg.
- Entry: `REG-03` or `REG-06`; spot within ±0.25% of K2; `BBW < BBW_p20` and
  `ADX14 < 25`; net credit ≥ 0; modelled `L_max ≤ 2%` of equity.
- Exit: 60% of maximum theoretical profit; structural stop at
  `L_max = W − credit`; rejected if `L_max ≤ 0`.

**STRAT-12 — Epoch VWAP Pullback Long Call**

- Structure: long slight-OTM call (Δ 0.30–0.40).
- Entry: `REG-01`; above epoch VWAP through the active epoch; pullback to VWAP
  ±0.1%; bullish reversal candle; `RSI14 ≥ 45`.
- Exit: −20% premium or a close below VWAP by > 0.25%; target +35%; prior swing
  high rejection also exits.

**STRAT-13 — Epoch VWAP Rejection Long Put**

- Structure: long ATM put.
- Entry: `REG-02`; below epoch VWAP; rally to VWAP ±0.1% with a bearish reversal
  candle; `RSI14 ≤ 55`.
- Exit: −20% premium or a close above VWAP by > 0.25%; target +35%; prior swing
  low rejection also exits.

**STRAT-14 — Diagonal / Calendar Spread**

- Structure: short near-expiry ATM call, long far-expiry ATM/slight-OTM call.
- Entry: `REG-03`; near DTE ≤ 2, far DTE ≥ 7; spot within 0.25% of the strike;
  near-expiry IV ≥ far-expiry IV.
- Exit: +25% of net debit; stop at −20%; close before near-expiry settlement.

**STRAT-15 — Expiry-Day 0DTE Gamma Scalp**

- Structure: long deep-ITM call or put (Δ 0.70–0.80), expiring at the next
  12:00 UTC settlement.
- Entry: expiry day, inside the configured pre-settlement window; `REG-01`,
  `REG-02` or `REG-05`; breakout from the active range with a volume spike.
- Exit: +50% premium; stop at −25%; 25-minute hard time stop; trail to breakeven
  at +25%. No expired contract may be carried.

**STRAT-16 — Bollinger Squeeze Breakout Debit Spread**

- Structure: long call at ATM+1W, short call at ATM+3W (mirror for puts).
- Entry: `REG-05`; bands inside Keltner for ≥ 12 periods; 15-minute close
  outside the band with expanding bandwidth.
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
- Exit: +60% ROI; stop if underlying falls below the short strike or reverses
  1.0%; exit on `RSI14 > 85` exhaustion.

**STRAT-19 — Extreme Band Reversion Butterfly**

- Structure: long call butterfly centered at epoch SMA20 when oversold below
  −2.5σ; long put butterfly centered at SMA20 when overbought above +2.5σ; ±1W
  wings.
- Entry: `REG-04`; candle wick outside 2.5σ and close back inside 2.0σ; RSI
  divergence against price.
- Exit: price reaches SMA20; +35% profit; stop at −30% of planned risk.

**STRAT-20 — Epoch-Open Multi-Tranche Scalp**

- Structure: long ATM call or put in the epoch opening direction, entered
  00:00–00:30 UTC only.
- Entry: `REG-01` or `REG-02`; 1-minute Supertrend flip with tick surge >
  3× the configured baseline; high-volume 1-minute confirmation.
- Exit: first 50% at +15% premium; second 50% trails a 1-minute Chandelier stop
  at 2 × ATR14; hard stop at −12% initial premium.

### 11.4 Contract integrity rules

- A candidate whose instrument is absent from the validated cache is rejected.
- A candidate whose expiry has passed is rejected.
- A perp leg must be paired with an option structure; standalone perp entries are
  rejected.
- A multi-leg structure whose any leg is unfillable is rejected atomically.
- Sizing, `L_max`, fees and funding use the settlement currency's atomic unit.
- No strategy may hard-code a BTC/ETH strike, width, lot, multiplier or expiry.

---

## 12. TELEMETRY AND OBSERVABILITY

- `POWER_OFF`: on-demand `/api/snapshot` only; no stream, no polling, no timers,
  no sockets.
- `POWER_ON` / `AUTOTRADER_RUNNING`: SSE for state, positions, risk, funding and
  ledger changes; no client polling.
- `TAKE_BREAK`: modal state pushed; scanning paused.
- Every state transition, risk verdict, funding accrual, settlement and trade
  close writes an audit row.
- PowerStation control: `POST /api/power/state` (ADR-008), loopback-only,
  same State Sentinel and `trg_power_off_guard` backstop.
- Backups: atomic SHA-256 zip, WAL checkpoint, no `.env`.

---

## 13. PHASE BOUNDARY

| Component | Status |
|---|---|
| Web shell, port 6262, PowerGate frame, SQLite harness | Implemented |
| Crypto schema, integer scales, funding table | Implemented in this phase |
| Governance hashes, mirrors, CI, backups | Implemented |
| Delta public REST/WS adapter | IMPLEMENTED (Step 2) |
| Live ingestion worker | PENDING |
| PowerStation state webhook | IMPLEMENTED (Step 3) |
| G0–G7 regime classifier | IMPLEMENTED |
| 20 bounded strategy contracts | IMPLEMENTED (register) |
| Strategy signal evaluators | PENDING |
| Layer 4 crypto sentinel | IMPLEMENTED (Phase 3.3) |
| Experience scorecard | IMPLEMENTED (Phase 4.1) |
| Depth-aware paper matcher | IMPLEMENTED (Phase 4.2) |
| Session horology | IMPLEMENTED (Phase 4.3) |
| Candidate dispatch pipeline | IMPLEMENTED (Phase 4.4) |
| Live orchestration | IMPLEMENTED (Phase 5.1) |
| Visual identity assets | IMPLEMENTED (Phase 5.2) |
| Reactive dashboard | IMPLEMENTED (Phase 5.3) |
| Live bootstrap and cutover | IMPLEMENTED (Phase 5.4) |
| Fee/tax/funding engine | PENDING |
| Multi-leg paper execution | PENDING |
| 002 crypto ledger migration (120 buckets, score/candle/risk tables) | IMPLEMENTED |
| Private execution / deposits / withdrawals | PROHIBITED |
| Backtesting | PROHIBITED |

No pending component may be implemented with an invented parameter. Resolve
`OPEN_QUESTIONS.md` first.

---

## AMENDMENT 2.0.0 — ACTIVE ENGINE TOPOLOGY

### 1. Lifecycle

```text
POWER_ON/AUTOTRADER_RUNNING
  feed thread (public WS) ──► CandleRing per underlying
                              ├─ regime (G1–G6, continuity ladder for G7)
                              ├─ MarketView (trigger inputs)
                              └─ DirectionalAssessment (six states + confidence)
  sweeper (30s)
    ├─ hydration retry (public REST, below 160 bars)
    ├─ ticker refresh when stale (public REST)
    ├─ feed reconnect if the socket died
    ├─ closed-bar catch-up after a gap
    ├─ funding accrual (00/08/16 UTC)
    └─ automatic exits (independent of entries)
  bar close ──► per-underlying pipeline
                ├─ strategy eligibility for THAT underlying's regime
                ├─ trigger OR documented assessment entry
                ├─ option → perpetual → spot contract selection
                ├─ Liquidity Gate L-1…L-8
                ├─ fresh portfolio rebuild
                ├─ Sentinel Gates 1–12
                ├─ atomic paper fill
                └─ fresh portfolio rebuild
POWER_OFF
  registry teardown: feed, sweeper; rings, tickers, books cleared
```

### 2. Independent underlyings

`Orchestrator.symbols` is `BTCUSD, ETHUSD, SOLUSD, XRPUSD`. Each has its own
ring, regime, view and assessment. A BTC bar dispatches only the BTC candidate
set; the resolver receives `regime_by_underlying` and never applies BTC's
regime to ETH, SOL or XRP. `market_views` and `assessments` are keyed by
underlying, matching the resolver's lookup.

### 3. Directional intelligence

`app/domain/intelligence.py` is pure and deterministic. It emits a signed score
(−100…+100), confidence (0…100), six-state classification and an observation
list. `HIGH_VOLATILITY` requires ATR percentile ≥ 85, ATR/price ≥ 3%, or a
bandwidth percentile ≥ 90 in a non-trending tape. A directional state takes
precedence over high volatility when the score is decisive. The layer never
orders.

### 4. Instrument capability

`app/domain/venue.py` builds the matrix from public `/v2/products`:
options (BTC, ETH), perpetuals (BTC, ETH, SOL, XRP), spot (four crypto/INR
pairs), and the cross-pair check (BTCETH / USDTINR). The matrix is persisted in
`instrument_capabilities` and rendered in the UI. A listed product that is not
in the register is reported `NOT_AUTHORISED`; a register product the venue does
not list is `NOT_AVAILABLE`.

### 5. Execution split

- `app/engine/matcher.py`: option parents, bounded payoff, multi-leg atomic.
- `app/engine/direct.py`: perpetual/spot parents, linear P&L, funding, margin,
  cash/inventory.
- `app/engine/position_manager.py`: stop/target/trail/time/expiry/risk-off.
- `app/engine/scorecard.py`: one classifier for both paths.
- `app/engine/funnel.py`: persisted stage/reason counters keyed by IST day.

### 6. Idempotency

The signal event and the trade are separate identities. `signal_key` is unique;
`trade_id` is derived from it. A repeated evaluation is rejected; a later bar is
a new event. The matcher/direct transaction writes the signal row, order,
position, trade risk and (at close) the score and exit event atomically.

### 7. Dashboard truth

The dashboard shows only persisted state: candles evaluated, bullish/bearish
assessments, signals, candidates, contract/liquidity/Sentinel/duplicate
rejections, entries, closed positions, W/L/S and promotion/demotion counts, plus
the per-underlying assessment and the capability matrix. There is no client-side
polling loop; the SSE stream is the only live channel and it closes in
`POWER_OFF`.

---

## AMENDMENT 3.0.0 — VENUE-INDEPENDENT MULTI-ASSET TOPOLOGY

```text
venue registry (app/domain/venues.py)
  ├─ DELTA_INDIA        option chain + perps + INR spot
  ├─ BINANCE_SPOT       USDT/USD spot (813 verified pairs)
  └─ BINANCE_FUTURES    perpetual + dated USDT-M futures (562 products)

discovery
  per-venue public products/tickers → normalised InstrumentSpec/Ticker
  → instruments(exchange, symbol, class, quote, sizes, fees, margin, expiry)
  → universe_assets (dynamic register)
  → instrument_capabilities + exchange_health

market data
  28-symbol watchlist: Delta perps/spot + Binance spot/futures majors
  Delta WS feed + REST catch-up for every venue
  one CandleRing per qualified symbol, one assessment per closed bar

opportunity engine
  all assessments → strategy compatibility → executable structure
  → expected net R/R and rank score → Liquidity Gate L-1…L-8
  → fresh portfolio snapshot → Sentinel Gate 1…11 → atomic paper fill
  → fresh portfolio snapshot

wallet / learning
  wallet_ledger (INR/USDT/USD/crypto per exchange)
  combination_outcomes + strategy_instrument_stats (strategy×instrument×
  direction×regime×timeframe×exchange)
  promotion is evidence-gated; Sentinel and sizing are untouched
```

Venue-qualified symbols are `EXCHANGE:VENUE_SYMBOL`; legacy Delta symbols
remain valid. `venues.underlying_for` is exact and handles `_INR`, `USDT`,
perpetual and option forms without prefix guessing.

The engine dispatches one ranked universe cycle per closed bar once every warm
ring is current; a stale venue is excluded after two bar intervals instead of
blocking the others.

---

## AMENDMENT 3.0.1 — DYNAMIC EVALUATION SET

`Orchestrator._select_dynamic_universe` ranks persisted eligible instruments by
turnover, open interest, spread and data quality with per-exchange/class quotas.
Up to 80 symbols are hydrated; open positions are always retained. The
selection is refreshed by the sweep every 300 seconds. `_apply_dynamic_universe`
adds rings for new selections, removes rings with no exposure and restarts the
Delta feed subscription when its symbol set changes.

Each closed bar now triggers one ranked cycle per instrument that has a fresh
assessment, rather than letting the first arriving instrument or a fixed list
decide the cycle. Duplicate signal keys still suppress repeated entries.
