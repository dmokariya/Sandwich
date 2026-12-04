# SANDWICH — RISK MANAGEMENT

**Document ID:** `DOC-SW-RISK-001`  
**Version:** `1.8.0-LOCKED`
**Status:** `PERMANENT — UNIVERSE AND LIQUIDITY GATE`
**Authority:** Layer 4, out-of-band risk authorization.

This document freezes the crypto risk sentinel, holding horizons, exchange fees,
funding and fail-closed protocol. The Phase 3.3 implementation is
`app/domain/sentinel.py`; the Phase 4.3 horology implementation is
`app/engine/horology.py`. Both must match this document exactly.

---

## 1. AIR-GAPPED AUTHORITY

1. Layer 4 is independent of strategy, scoring, diagnostics and scheduling.
2. It receives candidate intent and returns an immutable `APPROVE` or `VETO`.
3. It has absolute veto over every candidate, order, quota and learning output.
4. A missing, stale, NaN or indeterminate input is a `VETO`.
5. Every verdict is append-only and recorded before execution.
6. No strategy may read, edit, queue past or reinterpret a verdict.
7. Sizing is locked at one baseline contract per parent trade. No score, vega,
   diagnostic or quota may scale it.

```text
Layer 4 veto  >  50-trade hunting target
```

The 50-trade target is a ceiling, never a forced quota. No synthetic trade,
fabricated quote or low-conviction entry may fill a shortfall.

---

## 2. SEVEN PRE-TRADE GATES (PLUS THE RESERVED FUNDING GATE)

Every candidate must pass the Liquidity Gate in §2B and all seven Sentinel gates
simultaneously. One failure is a veto. Gate 8 is frozen but reserved: it can
only fire on a funding-bearing hedge leg, and the matcher admits no perpetual
leg yet, so it is dormant rather than bypassed.

### Gate 1 — Daily portfolio net loss ceiling

```text
DailyNetPnL = realized_today + unrealized + accrued_funding
Breach if DailyNetPnL ≤ −(0.05 × start_of_epoch_equity)
```

- Hard cutoff at **5.0%** of simulated equity at the start of the synthetic
  epoch (00:00 UTC).
- Breach: veto all new entries for the remainder of the epoch, set
  `DEFENSIVE_HALT`, and manage existing positions according to their exits.

### Gate 2 — Trailing drawdown

```text
PeakEquity = max(PeakEquity, CurrentEquity)
DrawdownPct = (PeakEquity − CurrentEquity) / PeakEquity
Breach if DrawdownPct > 0.10
```

- Cap: **10.0%**.
- Breach: permanent halt until explicit owner re-authorization.

### Gate 3 — Margin utilisation

```text
ProjectedUtilization =
    (CommittedMargin + CandidateMargin + HedgeMargin) / WalletEquity
Breach if ProjectedUtilization > 0.80
```

- Cap: **80.0%**. At least 20.0% cash buffer must remain.
- `HedgeMargin` for a permitted perpetual hedge leg is `notional ×
  initial_margin`, read from the instrument row (`BTCUSD`/`ETHUSD` 0.50%,
  `SOLUSD`/`XRPUSD` 1.00% at ratification). Leverage is never assumed. A
  missing `initial_margin` is a veto.

### Gate 4 — Delta basket limit

```text
NetDelta_U = Σ_option (delta × quantity × contract_multiplier)
           + Σ_perp   (side_sign × quantity × contract_multiplier)
Breach if |NetDelta_U| > 2.50   (evaluated separately per Annex A underlying)
```

- Applies separately to each Annex A underlying. A SOL hedge may never offset
  BTC delta.
- A perpetual hedge contributes `±1 × quantity × contract_multiplier` to its
  own underlying's basket and zero to every other basket.
- `contract_multiplier` is the economic contract size stored in 1e-8 units
  (`100,000` = 0.001 BTC per option lot; `1,000,000` = 0.01 ETH). The cap is in
  units of the underlying asset and is intentionally unchanged at 2.50.
- Example: one ATM call with `delta = 0.50` and `quantity = 1` contributes
  `0.50 × 1 × 0.001 = 0.0005 BTC`. One thousand such contracts contribute
  `0.50 BTC`, safely below the cap.
- Includes the candidate and any perpetual hedge.
- If a delta solver fails or returns NaN, use the conservative proxy:
  deep ITM `±0.90`, ITM `±0.70`, ATM `±0.50`, OTM `±0.30`, deep OTM `±0.10`.
- A failed proxy is still a veto.

### Gate 5 — Concurrency

```text
OpenParents ≤ 8
OpenPerStrategy ≤ 2
```

- Live means `status <> 'CLOSED'`, including `MANUAL_CONTROL` and
  `PARTIALLY_CLOSED`.
- A candidate counts as one parent position.

### Gate 6 — Tail-risk concentration

```text
TailRisk_U = Σ R_contract,p + R_contract,candidate
Breach if TailRisk_U > 0.35 × WalletEquity
```

- Cap: **35.0%** of equity per underlying.
- `R_contract` is the absolute worst-case contract loss `L_max`.

### Gate 7 — Vega and oracle integrity

```text
NetVega_U = Σ (vega_micro_usdt_per_vol_point × quantity) + candidate_vega
Breach if |NetVega_U| > 5,000,000 micro-USDT per 1.0 vol point
```

- Owner E4 baseline: **5,000,000 micro-USDT** = 5.00 USDT per 1.0 implied-vol
  point. This is the frozen test threshold that unlocks candidate evaluation.
- The value remains a versioned risk parameter. If it is unset, non-numeric or
  unavailable, Gate 7 is `FAIL-CLOSED` and vetoes the candidate.
- The cap is a test baseline, not a claim that 5 USDT is optimal for every
  BTC/ETH book; production calibration is an owner amendment.
- The oracle guard also vetoes when:
  - absolute mark/index divergence exceeds **1.0%**;
  - mark or index is stale beyond **5 seconds**;
  - the public feed is disconnected, fragmented or returns NaN.

### Gate 8 — Funding drag and flip (RESERVED)

```text
ProjectedFunding_8h = Σ (notional × funding_rate_8h)
Breach if |ProjectedFunding_8h| > 0.0005 × WalletEquity
Breach if funding_8h changes sign against the hedge direction for 3 consecutive cycles
```

- Reserved: it applies only to a funding-bearing hedge leg. Perpetual execution
  is not wired (the matcher admits CALL/PUT legs only), so no candidate can
  reach this gate today. Being unreachable is not a bypass.
- When perpetual execution lands, the gate is mandatory: a perpetual-only book
  is constitutionally absent and is a Gate 8 veto by construction.
- Accrued funding is also part of Gate 1's `DailyNetPnL`.
- The rate comes from the public feed and is persisted per cycle in
  `funding_rates`. A stale or missing rate is a veto.

No gate is advisory. No gate can be disabled by configuration.

---

## 2B. LIQUIDITY GATE (PRE-TRADE SELECTION, BEFORE GATE 1)

Constitution Article IV §4.6. No candidate reaches Gate 1 unless every leg
passes all applicable tests. The Gate reads public data at proposal time; an
unmeasurable leg is a veto, never a skip-and-default.

| ID | Test | Threshold | Source |
|---|---|---|---|
| L-1 | instrument live and operational, expiry beyond the settlement buffer | `now + 15 min` | `/v2/products` |
| L-2 | two-sided quote present | `bid > 0`, `ask > bid` | `/v2/tickers` |
| L-3 | quoted spread against the underlying index | ≤ **5 bps** | `(ask − bid) / index` |
| L-4 | top-of-book resting size covers the leg quantity (L2 when present, otherwise the venue's quoted size) | `Q` | `l2_updates` or quotes |
| L-5 | expiry 24h turnover and open interest | ≥ **1,000,000 USD** and ≥ **250,000 USD** | `/v2/tickers` |
| L-6 | leg open interest, at the lower of the fixed floor and 25% of `L_max` | ≥ **50,000 USD** | `/v2/tickers` |
| L-7 | perpetual: turnover, OI, spread, funding | ≥ **5,000,000 USD**, ≥ **1,000,000 USD**, ≤ **5 bps**, `abs(funding_8h) ≤ 0.05%` | `/v2/tickers` |

Rules:

- L-3 is measured against the underlying index, not against the premium. A cheap
  wing is not illiquid merely because its premium is small.
- L-4 accepts a single level when that is all the venue quotes; it never invents
  depth and never substitutes a different strike.
- L-5 and L-6 are per expiry and per leg. A liquid ATM strike does not qualify an
  illiquid wing.
- One failing leg skips the parent. No leg is swapped, widened or defaulted.
- Thresholds are frozen here; changing one is an owner amendment and a re-pin.

**Evidence.** At the audited front expiry, L-3 plus L-6 at the 50k floor retain
47 of 147 BTC legs and 14 of 80 ETH legs — enough for ATM-centred spreads,
condors and calendars, and deliberately not enough for the 30–55 bps wings.

`app/engine/pipeline.py` implements this Gate as `LiquidityGate`; every
rejection is reported with its `L-*` id in the cycle's veto list.

---

## 2A. LAYER 1/2 OBSERVATION (NO HARD SCORE GATE, NO STATISTICAL PRIORITY)

The experience score, win rate, R-multiple and LCB are observations. They are
never execution vetoes and never dispatch controls. The only execution veto is
Layer 4.

### 2A.1 Outcome rule

A closed trade is classified after all fees, GST, slippage applied in the fill,
funding and the 1% TDS reserve:

```text
R_i = net_realized_paper_capital / R_plan
WIN      if R_i >= +0.35
SCRATCH  if -0.10 <= R_i < +0.35
LOSS     if R_i < -0.10
```

Only WIN/LOSS move the integer Article VI counters. The economic R-band absorbs
fee noise and micro-paisa/micro-cent drift. A missing or non-positive `R_plan`
fails closed.

### 2A.2 No statistical priority queue

Strategy eligibility is the frozen structural set:

```text
Eligible(R_j) = { S_i | R_j ∈ eligible_regimes(S_i) }
```

Dispatch order is deterministic (registry order, then underlying). No score,
sample count, LCB, win rate, variance or standard deviation may add, remove,
reorder or suppress a candidate. A negative bucket is never culled and is never
placed last.

### 2A.3 Layer separation

- Layer 1/2 record outcomes; they cannot approve, rank or suppress execution.
- Layer 3 LCB is observational for every `n >= 2`.
- Layer 4 can veto any candidate. Observation never overrides risk.
- The 10-win `+10` / 10-loss `−5` integer score is unchanged.
- Sizing remains one baseline structure per parent trade; structural leg ratios
  are fixed by the strategy contract and are not size scaling.

## 3. FAIL-CLOSED PROTOCOL

| Condition | Result |
|---|---|
| Missing price, mark, index, vega or delta | `VETO` |
| NaN / infinity in any upstream layer | `VETO` |
| Risk service unavailable | `VETO` |
| Unknown strategy or regime | `VETO` |
| Missing `R_plan` or `R_contract` | `VETO` |
| `R_plan > R_contract` | `VETO` |
| Expired instrument / reduced metadata | `VETO` |
| Margin or tail cap breach | `VETO` |
| 50-target shortfall | No effect on risk; report honestly |

A veto is recorded in `risk_events` with the failed gate, metrics and timestamp.
No dependent order may be written after a veto.

---

## 4. HOLDING HORIZONS AND SETTLEMENT

Crypto is 24/7. The mandatory maximum holding horizon by family is:

| Family | Strategies | Maximum hold |
|---|---|---|
| Scalp | STRAT-15, STRAT-20 | 30 minutes |
| Momentum | STRAT-01, STRAT-02, STRAT-12, STRAT-13 | 4 hours |
| Directional spread | STRAT-03, STRAT-04, STRAT-05, STRAT-06, STRAT-16, STRAT-17, STRAT-18 | 8 hours |
| Range / theta | STRAT-07, STRAT-08, STRAT-11, STRAT-19 | 12 hours |
| Volatility event | STRAT-09, STRAT-10 | 4 hours |
| Calendar | STRAT-14 | 72 hours or near-expiry settlement |

Hard exit:

```text
min(family_cap, contract_expiry − 15 minutes)
```

- The 15-minute settlement buffer prevents a zombie position crossing expiry.
- Expiring options must settle or close; an expired contract may never remain
  `OPEN`.
- Perpetual hedges have no expiry but remain subject to the family cap and
  funding.
- Multi-day holds are permitted only inside the family cap and before the buffer.

Delta Exchange India settlement is read from the instrument's own `expiry_at`.
At ratification BTC and ETH options expire at **12:00 UTC (17:30 IST)** and
XAUT options at **16:00 UTC**. The synthetic accounting epoch is **00:00 UTC**;
perpetual funding is accrued at **00:00, 08:00 and 16:00 UTC**.

---

## 5. DELTA INDIA FEE, TAX AND FUNDING MODEL

### 5.1 Option fees

```text
notional_underlying = underlying_mark × contract_multiplier × quantity
option_premium      = option_price × contract_multiplier × quantity
```

| Component | Baseline |
|---|---|
| Taker | `min(0.0003 × notional_underlying, 0.10 × option_premium)` |
| Maker | Tier 1: `min(0.0003 × notional_underlying, 0.10 × option_premium)`; tier 2 `0.0002` only by explicit schedule |
| GST | `0.18 × exchange_fee` |
| TDS (Section 194S) | `0.01 × applicable transfer consideration`, where applicable |
| 30% VDA | external reporting note on gross positive P&L; not a net deduction |
| Funding | `ROUND_HALF_UP(notional × funding_rate_e8 / 10^8)` per 8-hour cycle, hedge legs only, booked to the parent `trade_id` |

Taker fee, GST and TDS reserve use integer ceiling division; funding uses
`ROUND_HALF_UP`. `cost_model_version` is stored on every order, position and
trade.

### 5.2 Slippage (L2 depth-aware, ADR-010)

Applied once, inside the fill:

```text
slippage_atomic = max(
    ceil((ask_atomic − bid_atomic) / 2),
    abs(VWAP_atomic(Q) − top_atomic),
    ceil(0.0020 × ltp_atomic)
)
```

- `VWAP_atomic(Q)` walks the resting L2 side up to quantity `Q`.
- If resting depth is below `Q`, the unfilled quantity is priced at the worst
  observed level plus one `illiquidity_step_bps_e8` step (20 bps baseline).
- `top_atomic` is the best bid for a sell and the best ask for a buy.
- The floor is 20 bps of LTP.
- All components are integer `_micro_usdt`; ceiling division is used.
- Slippage is never a friction line and is never added twice.

### 5.3 TDS reserve and net paper capital

Owner E3 baseline:

- On a gross positive transfer settlement where Section 194S applies, move 1%
  into an out-of-band `TDS_RESERVE` bucket.
- The reserve is not available for margin, sizing or new entries.
- Reported net realized paper capital is **post-TDS reserve**.
- The reserve is a settlement/tax bucket, not a trading fee and not a reason to
  duplicate the charge in the friction line.
- The 30% VDA rate remains an external reporting note on gross positive paper
  P&L; it is not deducted from net trading P&L.

```text
net_realized_paper_capital =
    gross_pnl − exchange_fee − GST − funding − tds_reserve
```

`R_i` is classified by the thresholds in §2A.1: `>= +0.35` WIN,
`[-0.10, +0.35)` SCRATCH, `< -0.10` LOSS. A missing `R_plan` is a veto.

### 5.4 Contract multipliers

Instrument metadata is authoritative. For deterministic test fixtures only:

| Underlying | Fallback contract multiplier |
|---|---|
| BTC | 0.001 BTC per option lot |
| ETH | 0.01 ETH per option lot |

Perpetual contract values are never defaulted: `BTCUSD` 0.001 BTC, `ETHUSD`
0.01 ETH, `SOLUSD` 1 SOL and `XRPUSD` 1 XRP are read from the instrument row. A
missing value vetoes the hedge.

A production candidate with missing or invalid metadata is `VETO`; the fallback
never overrides a live instrument spec.

### 5.5 Versioned ambiguity

The maker tier, TDS applicability/base and per-contract funding convention are
versioned configuration. They are not guessed in code. If the relevant schedule
is unset or expired, the risk gate is `FAIL-CLOSED`.

---

## 6. POSITION AND POWER GUARDS

- `POWER_OFF` is refused while any position has `status <> 'CLOSED'`.
- The rule is enforced in application logic and in `trg_power_off_guard`.
- A partial close, manual-control position or unsettled expiry blocks power-off.
- `POWER_OFF` terminates workers and closes all sockets; idle CPU is `0.0%`.
- On restart, positions are reconciled before any new entry is authorized.

---

## 7. FROZEN CONTRACTS

### 7.1 `risk_events` (append-only)

```text
id, created_at, gate_id, candidate_id, verdict, reason,
metrics_json, cost_model_version
```

`UPDATE` and `DELETE` are prohibited.

### 7.2 Candidate evaluation order

```text
strategy eligibility → regime → L_max/R_plan/R_contract
→ L-1…L-7 → fees/funding → Gate 1…Gate 7 → execution
```

Any failure before the terminal execution step produces a veto, not a partial
order.

---

## 2C. CAPACITY AND PORTFOLIO RISK (AMENDMENT 2.0.0)

The previous eight-parent ceiling was a hard-coded bottleneck, not a risk
calculation. It is replaced by a declared capacity of **20 open parents**, with
**4** per strategy and **8** per underlying. The increase is admissible only
because the following portfolio gates bind at the same time.

### Capacity arithmetic at 10,000 USDT paper equity

| Control | Frozen limit | Worst case at 20 parents |
|---|---|---|
| Tail risk (`R_contract`) | 35% of wallet per underlying | ≤ 20% if each parent's bounded loss is ≤1% of equity |
| Margin utilisation | 80% projected | Gate 3 evaluates each entry against the committed margin |
| Net vega | 5,000,000 micro-USDT | Gate 7 |
| Net delta | 2.50 per underlying | Gate 4 |
| Directional concentration | 60% of wallet | Gate 9 |
| Single-underlying exposure | 45% of wallet | Gate 10 |
| Available cash | 10% floor | Gate 11 |

For a linear parent the denominator is the **full notional**, not the stop
distance: the stop is an operational bound, not a contractual cap. A perpetual
can gap through its stop; the conservative `R_contract` therefore makes the
tail-risk gate stricter for linear instruments than for a defined-risk option
spread.

### Gate 9 — Directional concentration

```text
(long_notional  + candidate_notional) / wallet <= 60%   for a non-negative delta
(short_notional + candidate_notional) / wallet <= 60%   for a negative delta
```

Long and short books are measured separately. A hedge that reduces one side
does not create room on the other.

### Gate 10 — Single-underlying exposure

```text
(gross_exposure_underlying + candidate_notional) / wallet <= 45%
```

Option notional is `|delta| × index × quantity × multiplier`; linear notional is
`mark × quantity × multiplier`. Missing index or mark fails closed.

### Gate 11 — Available cash

```text
available_cash - candidate_margin >= 10% of wallet
```

`available_cash` is wallet cash less committed margin. Spot entries debit their
full notional from cash at fill; a spot parent that would take cash below the
floor is vetoed before execution.

### Snapshot freshness

`ForwardExecutionPipeline` rebuilds the `PortfolioState` before every candidate
and again after every successful fill. If the provider returns `None`, the
batch stops and the remaining candidates are recorded as
`STALE_PORTFOLIO_SNAPSHOT`. `app/engine/pipeline.py` never reuses a pre-fill
snapshot to approve a later entry.

### Position recycling

Capacity is a concurrent bound, not a daily quota. Once a parent closes, its
slot is free on the next sweep. The exit engine runs independently of the entry
scanner, so a stopped-out or expired parent cannot hold a slot indefinitely.

### Fifty entries per IST day

The counter is `COUNT(DISTINCT trade_id)` over the Asia/Kolkata calendar day
(+05:30, no DST). The ceiling remains 50. If the engine produces fewer, the
funnel reports the exact rejection counts; no gate is relaxed to close the gap.

---

## 2D. AUTOMATIC EXIT RISK (AMENDMENT 2.0.0)

Every open parent carries an explicit exit policy derived from its strategy:
`stop_fraction` and `target_fraction` of `R_contract`, an optional trailing
arm/distance, and the family holding cap. The position manager enforces, in
order:

1. expiry settlement (an expired contract cannot remain open);
2. forced risk-off (daily-loss or drawdown floor breached);
3. stop-loss;
4. profit target;
5. trailing stop (single-leg parents only);
6. holding cap / expiry proximity.

A failed exit (missing quote, failed transaction) leaves the position `OPEN`
and retries on the next sweep. It is never silently marked closed.

### Candidate evaluation order (supersedes §7.2)

```text
strategy eligibility → assessment/trigger → regime
→ L_max / R_plan / R_contract → L-1…L-8 → Gate 1…Gate 12
→ fresh portfolio rebuild → execution → fresh portfolio rebuild
```

The Liquidity Gate now includes **L-8** for spot: a two-sided quote, a spread at
or below 5 bps of the venue index, measurable 24h turnover above 5M USDT, and a
present top-of-book size. Spot has no open interest and no expiry, so L-5/L-6
do not apply to it.

---

## 2E. MULTI-VENUE AND CORRELATION RISK (AMENDMENT 3.0.0)

- Positions in the same underlying on different venues share Gate 4 (delta),
  Gate 6 (tail risk) and Gate 10 (single-underlying exposure). Gate 12 bounds
  aggregate gross correlated-bucket exposure at 80% of wallet.
- `max_correlated_exposure_pct` bounds the aggregate gross exposure of the
  correlated crypto bucket. Venue diversification does not create new risk
  budget.
- Perpetual and dated-future margin is venue-specific: Binance USDT-M metadata
  supplies required/maintenance margin and liquidation fee; Delta metadata
  supplies its own. The paper engine stores the liquidation distance and exits
  at liquidation before the stop when the mark crosses it. A stop is never
  assumed to fill first.
- Partial fills scale every leg of a parent by the same factor. The unfilled
  remainder is not matched at an invented price; the order is recorded
  `PARTIALLY_FILLED` and the position quantity is the filled quantity.
- Exchange health is a risk input: a venue with repeated discovery failures or
  stale quotes cannot dispatch. The failure is persisted in `exchange_health`
  and the funnel.
- Internal wallet balances are separated by exchange. A conversion is recorded
  with its exact rate; an insufficient internal balance is a veto, not an
  overdraft.

---

## AMENDMENT 2026-11-25 — PRODUCTION RISK FLOOR

The frozen Sentinel maximums are unchanged. The production boot in
`app/main.py` applies a stricter operating floor:

- `max_positions_per_underlying = 1` — one parent per underlying.
- `max_daily_loss_pct = 0.0025` — 0.25% of start-of-day equity.

The 10% trailing drawdown, the per-strategy cap and all other Sentinel gates are
unchanged. Rationale: the 2026-11-20–24 paper review produced 129 parents from
only 35 unique underlying/bar signals; 125 parents were duplicate
same-underlying exposure and produced 76% of the loss. The tighter floor stays
in force until a forward paper sample demonstrates positive expectancy.
