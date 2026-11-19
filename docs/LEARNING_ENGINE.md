# SANDWICH — LEARNING ENGINE

**Document ID:** `DOC-SW-MATH-001`  
**Version:** `1.4.0-LOCKED`  
**Status:** `PERMANENT — CRYPTO OPTIONS FREEZE`  
**Authority:** Layers 1, 2 and 3. Layer 4 is in `RISK_MANAGEMENT.md`.

This document freezes the forward-learning mathematics. The Phase 4.1
implementation is `app/engine/scorecard.py`; it must match this document exactly.
Every monetary value is an integer in the declared atomic unit.

---

## 1. LAYERED MODEL

```text
Layer 4  Independent Risk Sentinel      veto authority
Layer 3  Statistical Diagnostics        observational only
Layer 2  Realized Expectancy & Costs    closed-trade outcome
Layer 1  Experience Scorecard           120 isolated buckets
```

Dependencies are one-way. Layer 4 never reads Layer 1 for permission. Layer 3
never changes size, score or eligibility. Layer 2 emits one immutable terminal
outcome. Layer 1 mutates one bucket.

---

## 2. NUMERICAL LAW

| Denomination | Suffix | Scale |
|---|---|---|
| INR | `_paise` | 1 INR = 100 |
| USDT | `_micro_usdt` | 1 USDT = 1,000,000 |
| BTC base quantity | `_satoshi` | 1 BTC = 100,000,000 |

- Money is stored only as integer atomic units.
- In-memory arithmetic uses fixed-point decimal. Fee and reserve components use
  integer ceiling division; non-fee components use `ROUND_HALF_UP` to the
  settlement unit before summing.
- `R_i` is a dimensionless decimal computed deterministically from integer
  atomic P&L; it never feeds a monetary column and is never compared as a binary
  float.
- Scratch classification is the R band `-0.10 <= R_i < +0.35`; exact zero is a
  subset.
- Owner E1 baseline: **micro-USDT is the primary contract ledger unit**. INR
  values use `_paise`; a currency conversion is recorded explicitly in an
  optional `fx_conversions` ledger and never applied implicitly.

---

## 3. LAYER 1 — CONSTITUTIONAL EXPERIENCE SCORECARD

### 3.1 Bucket space

Exactly 20 strategies × 6 regimes = **120 isolated buckets**:

```text
B = { (S_i, R_j) | i ∈ [1,20], j ∈ [1,6] }
```

No cross-bucket pooling, normalization or averaging is permitted.

### 3.2 Registers

| Register | Range | Initial | Mutation |
|---|---|---|---|
| `wins_counter` | `0…9` | 0 | `(wins + 1) % 10` on a win |
| `losses_counter` | `0…9` | 0 | `(losses + 1) % 10` on a loss |
| `experience_score` | `(−∞,+∞)` | 0 | `+10` on win wrap, `−5` on loss wrap |
| `total_promotions` | `≥0` | 0 | `+1` on each `+10` |
| `total_demotions` | `≥0` | 0 | `+1` on each `−5` |

### 3.3 Terminal trigger

Layer 1 is evaluated only when the **parent trade and all legs are completely
closed**. Open legs, partial fills and intra-trade marks have no effect.

The trade's entry regime is irrevocable. A later regime change is observational
metadata and never reassigns the bucket.

#### 3.3.1 R-multiple outcome classification

A closed parent trade is classified from its post-cost R-multiple, not from raw
net P&L:

```text
R_i = net_pnl_atomic / R_plan_atomic
```

```text
WIN      if R_i >= +0.35
SCRATCH  if -0.10 <= R_i < +0.35
LOSS     if R_i < -0.10
```

- The numerator includes all exchange fees, GST, slippage-in-fill, funding and
  the 1% TDS reserve.
- The thresholds are compared as exact decimal values, never binary floats.
- A trade between −0.10R and +0.35R is economically neutral: neither counter
  moves and no score changes.
- A missing or non-positive `R_plan` rejects the trade before classification.

#### 3.3.2 Integer score law

The score is a pure signed integer. No half-points, no floats and no schema
change are permitted.

- 10th qualifying win: `experience_score += 10`, `wins_counter = 0`.
- 10th qualifying loss: `experience_score -= 5`, `losses_counter = 0`.
- The opposite counter is untouched.
- The 10-event trajectory is exactly the Article VI law.

### 3.4 Atomic win update

```sql
UPDATE strategy_regime_matrix
SET experience_score  = experience_score
                      + CASE WHEN wins_counter = 9 THEN 10 ELSE 0 END,
    total_promotions  = total_promotions
                      + CASE WHEN wins_counter = 9 THEN 1 ELSE 0 END,
    wins_counter      = (wins_counter + 1) % 10
WHERE strategy_id = :strategy_id
  AND regime_id   = :regime_id;
```

`losses_counter` is deliberately untouched.

### 3.5 Atomic loss update

```sql
UPDATE strategy_regime_matrix
SET experience_score = experience_score
                     + CASE WHEN losses_counter = 9 THEN -5 ELSE 0 END,
    total_demotions  = total_demotions
                     + CASE WHEN losses_counter = 9 THEN 1 ELSE 0 END,
    losses_counter   = (losses_counter + 1) % 10
WHERE strategy_id = :strategy_id
  AND regime_id   = :regime_id;
```

`wins_counter` is deliberately untouched.

### 3.6 Scratch update

```text
-0.10 <= R_i < +0.35
→ no counter change
→ no score change
→ write one score_event with outcome SCRATCH
```

Exact zero is a subset of this neutral band. A fee-decayed micro-profit or
micro-loss does not trigger a promotion or demotion.

### 3.7 Idempotency and atomicity

- `score_events.trade_id` is `UNIQUE`.
- The parent trade close, the bucket update and the `score_events` insert commit
  in one `BEGIN IMMEDIATE` transaction.
- Replay or retry of the same `trade_id` is a no-op.
- If the update or insert fails, the whole transaction rolls back.

### 3.8 No retirement

A score of −500 is legal. No strategy is culled, expired, disabled or removed.
The 20 × 6 matrix is permanent.

Score and LCB are **ranking inputs, never hard execution vetoes**. A negative
bucket remains eligible for Tier 3 dispatch so it can earn its way back. A hard
`score >= 0` gate is prohibited because it would create an unrecoverable
absorbing state and violate Article VI.

### 3.9 Tiered candidate priority

Every eligible candidate is ranked after its R-multiple, score and sample count
are known:

| Tier | Condition | Dispatch |
|---|---|---|
| **Tier 1 — Proven edge** | `experience_score > 0` AND `n >= 5` AND `LCB_0.95 > 0` | First call on available concurrency |
| **Tier 3 — Recovery / weak expectancy** | `experience_score < 0` OR (`n >= 5` AND `LCB_0.95 <= 0`) | Only after higher tiers have no matching setup |
| **Tier 2 — Discovery / neutral** | Everything remaining (`experience_score == 0`, or `n < 5` with `experience_score >= 0`) | Fills remaining capacity after Tier 1 |

Classification precedence is Tier 1 → Tier 3 → Tier 2. This resolves the
boundary where `score == 0` and `LCB <= 0` by classifying it as Tier 3.

Dispatch precedence is Tier 1 → Tier 2 → Tier 3:

1. Fill available risk/concurrency capacity with Tier 1 candidates first.
2. If no Tier 1 setup matches the tape, admit Tier 2.
3. If neither Tier 1 nor Tier 2 matches, permit Tier 3, still subject to every
   Layer 4 gate.
4. A negative bucket is never removed and can recover through Tier 3 wins.
5. Ranking never overrides Layer 4.

### 3.10 Selection interlock

- **Experience score** is an integer ranking signal, not a hard gate.
- **LCB** is computed for `n >= 2`; it is used for Tier 1/Tier 3 ranking when
  `n >= 5`. For `n < 5` the bucket is Tier 2 discovery and Layer 3 remains
  observational.
- **Layer 4** remains the only execution veto.
- A Tier 1 candidate can still be vetoed by risk; a Tier 3 candidate can still
  execute if risk approves and higher tiers are empty. This is the zero-retirement
  recovery guarantee.

---

## 4. LAYER 2 — REALIZED EXPECTANCY AND COSTS

### 4.1 Dual risk denominators sealed at entry

```text
R_plan     = planned_stop_loss_atomic + planned_friction_atomic
R_contract = L_max_atomic
```

Both are computed at candidate construction, stored immutably, and must satisfy:

```text
0 < R_plan ≤ R_contract < ∞
```

If the inequality fails, the candidate is rejected before execution.

### 4.2 Realized R-multiple

```text
R_i = NetRealizedPnL_atomic / R_plan_atomic
```

Reported to four decimal places. `R_i` is a diagnostic scalar, never money.

### 4.3 Net settlement

```text
NetRealizedPaperCapital_atomic =
    GrossPnL_atomic
  − ExchangeFee_atomic
  − GST_atomic
  − Funding_atomic
  − TDSReserve_atomic
```

The TDS reserve is a separate tax bucket, not a duplicate friction line. The
score uses post-TDS net realized paper capital.

Slippage is not a fee line. It is applied once inside the fill price.

### 4.4 Delta Exchange India option fee schedule

| Component | Baseline |
|---|---|
| Taker fee | `0.0003 × notional_underlying`, capped at `0.10 × option_premium` |
| Maker fee | Tier 1: `0.0003 × notional_underlying`, same cap; tier 2 `0.0002` only by explicit schedule |
| GST | `0.18 × exchange_fee` |
| TDS (Section 194S) | 1% reserve on gross positive transfer settlement where applicable; out-of-band, not a trading fee |
| VDA 30% | external reporting note on gross positive P&L; **not** a net-P&L deduction |
| Funding | per 8-hour cycle, see `RISK_MANAGEMENT.md` |

Definitions:

```text
notional_underlying = underlying_mark × contract_multiplier × quantity
option_premium      = option_price × contract_multiplier × quantity
```

All four quantities are in the settlement atomic unit. Taker fee, GST and TDS
reserve use integer ceiling division (ADR-010); funding uses `ROUND_HALF_UP`.

Exact maker tier, TDS applicability/base and effective dates are versioned
configuration; they are not hard-coded into strategy code.

### 4.5 Slippage

Applied once, to the fill price:

```text
slippage_atomic = max(
    ceil((ask_atomic − bid_atomic) / 2),
    abs(VWAP_atomic(Q) − top_atomic),
    ceil(0.0020 × ltp_atomic)
)
```

`VWAP_atomic(Q)` walks the resting L2 side up to quantity `Q`. If resting depth
is below `Q`, the unfilled quantity is priced at the worst observed level plus
one `illiquidity_step_bps_e8` step (20 bps baseline). The three components are
integer atomic units; the maximum is applied once in the fill. A fill cannot be
improved by adding slippage to both the price and the friction sum.

### 4.6 R-multiple classification

```text
R_i >= +0.35              → WIN
-0.10 <= R_i < +0.35      → SCRATCH
R_i < -0.10               → LOSS
```

The thresholds are exact decimal constants. The neutral scratch band is
intentional; no binary-float epsilon is used.

---

## 5. LAYER 3 — STATISTICAL DIAGNOSTICS

### 5.1 Scope

Layer 3 is descriptive only. It cannot size a trade, alter a bucket, veto a
strategy, cull a strategy or change eligibility. Sizing is locked at **one
baseline contract** per parent trade.

### 5.2 Welford recurrence

For each `R_i` sample:

```text
n        = n + 1
delta    = x − mean
mean     = mean + delta / n
delta2   = x − mean
S        = S + delta × delta2
```

Sample variance and standard deviation:

```text
s² = S / (n − 1)        for n ≥ 2
s  = sqrt(s²)
```

### 5.3 Lower confidence bound

```text
LCB_0.95 = mean − t_0.95,n−1 × s / sqrt(n)
```

- `n < 2` → `NULL` / `INSUFFICIENT_SAMPLE`.
- `2 ≤ n ≤ 30` → Student's one-sided 95% t value at `df = n − 1`.
- `n > 30` → `1.645`.

Layer 3 is observational. LCB is a Tier 1 ranking condition when `n >= 5`; it is
never a hard execution veto and never changes position size.

### 5.4 Student's t lookup (one-sided 95%)

| n | df | t |
|---|---|---|
| 2 | 1 | 6.314 |
| 3 | 2 | 2.920 |
| 4 | 3 | 2.353 |
| 5 | 4 | 2.132 |
| 6 | 5 | 2.015 |
| 7 | 6 | 1.943 |
| 8 | 7 | 1.895 |
| 9 | 8 | 1.860 |
| 10 | 9 | 1.833 |
| 11 | 10 | 1.812 |
| 12 | 11 | 1.796 |
| 13 | 12 | 1.782 |
| 14 | 13 | 1.771 |
| 15 | 14 | 1.761 |
| 16 | 15 | 1.753 |
| 17 | 16 | 1.746 |
| 18 | 17 | 1.740 |
| 19 | 18 | 1.734 |
| 20 | 19 | 1.729 |
| 21 | 20 | 1.725 |
| 22 | 21 | 1.721 |
| 23 | 22 | 1.717 |
| 24 | 23 | 1.714 |
| 25 | 24 | 1.711 |
| 26 | 25 | 1.708 |
| 27 | 26 | 1.706 |
| 28 | 27 | 1.703 |
| 29 | 28 | 1.701 |
| 30 | 29 | 1.699 |
| >30 | — | 1.645 |

### 5.5 Failure behaviour

If a diagnostic calculation produces NaN, infinity or an undefined sample,
Layer 4 treats the candidate as vetoed. Diagnostics never become a trading
signal.

---

## 6. FROZEN TABLE CONTRACTS

Physical migration is intentionally deferred until owner sign-off. The following
contracts are normative for that migration.

### 6.1 `strategy_regime_matrix` (exactly 120 rows)

| Column | Type | Constraint |
|---|---|---|
| `strategy_id` | TEXT | `STRAT-01`…`STRAT-20` |
| `regime_id` | TEXT | `REG-01`…`REG-06` |
| `wins_counter` | INTEGER | `0…9` |
| `losses_counter` | INTEGER | `0…9` |
| `experience_score` | INTEGER | unbounded |
| `total_promotions` | INTEGER | ≥ 0 |
| `total_demotions` | INTEGER | ≥ 0 |
| `updated_at` | TEXT | ISO-8601 UTC |

Primary key: `(strategy_id, regime_id)`.

### 6.2 `score_events` (append-only)

| Column | Type | Constraint |
|---|---|---|
| `id` | INTEGER | primary key |
| `trade_id` | TEXT | **UNIQUE** |
| `strategy_id` | TEXT | FK |
| `regime_id` | TEXT | FK |
| `outcome` | TEXT | `WIN` / `LOSS` / `SCRATCH` |
| `score_delta` | INTEGER | `+10` / `−5` / `0` |
| `net_pnl_atomic` | INTEGER | signed |
| `r_multiple_x10000` | INTEGER | `R_i × 10,000` |
| `created_at` | TEXT | ISO-8601 UTC |

`UPDATE` and `DELETE` are prohibited. `outcome` is classified by the R-multiple
thresholds in §3.3.1; `score_delta` remains the integer `+10`, `−5` or `0`.

### 6.3 `trades`

```text
trade_id, strategy_id, regime_id, instrument_symbol, underlying,
settlement_currency, contract_multiplier, fx_conversion_id, lots (=1 baseline),
status, entry_at, exit_at, gross_pnl_atomic, exchange_fee_atomic, gst_atomic,
funding_atomic, tds_reserve_atomic, net_pnl_atomic, r_plan_atomic,
r_contract_atomic, cost_model_version
```

`status = 'CLOSED'` requires `exit_at`; entry risk fields are immutable.
`contract_multiplier` comes from instrument metadata; the BTC/ETH test fallbacks
are defined in `RISK_MANAGEMENT.md` and never override a live specification.
