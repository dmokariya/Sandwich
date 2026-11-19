# SANDWICH — RISK MANAGEMENT

**Document ID:** `DOC-SW-RISK-001`  
**Version:** `1.7.0-LOCKED`  
**Status:** `PERMANENT — CRYPTO OPTIONS FREEZE`  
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

## 2. SEVEN PRE-TRADE GATES

Every candidate must pass all seven simultaneously. One failure is a veto.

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
    (CommittedMargin + CandidateMargin) / WalletEquity
Breach if ProjectedUtilization > 0.80
```

- Cap: **80.0%**. At least 20.0% cash buffer must remain.

### Gate 4 — Delta basket limit

```text
NetDelta_U = Σ (delta × quantity × contract_multiplier)
Breach if |NetDelta_U| > 2.50
```

- Applies separately to BTC and ETH.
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

No gate is advisory. No gate can be disabled by configuration.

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

Delta Exchange India settlement is dynamic at **08:00 UTC (13:30 IST)** for the
relevant expiry cycle. The synthetic accounting epoch is **00:00 UTC**; funding
is accrued at **00:00, 08:00 and 16:00 UTC**.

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
| Funding | `round(notional × funding_rate_e8 / 10^8)` per 8-hour cycle |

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
→ fees/funding → Gate 1…Gate 7 → execution
```

Any failure before the terminal execution step produces a veto, not a partial
order.
