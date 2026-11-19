# SANDWICH — OPEN QUESTIONS

**Document ID:** `DOC-SW-OQ-001`  
**Version:** `4.0.0-LOCKED`  
**Status:** `FROZEN SCOPE — OWNER VALUES REQUIRED FOR LISTED PARAMETERS`  
**Phase:** `0.2.0-INIT`

No unresolved item may be inferred, defaulted or coded by an agent. A resolved
item is recorded with its determination and the specification it changed.

---

## PART A — RESOLVED BASELINE (DELTA INDIA CRYPTO)

### Q1 — Asset class and venue

**Determination:** `RESOLVED`

**Delta Exchange India** only. Universe: **BTC and ETH** derivatives:

- European cash-settled BTC/ETH calls and puts;
- BTC/ETH perpetual futures for underlying reference or synthetic delta hedge.

Public read-only access only:

```text
REST       https://api.india.delta.exchange
WebSocket  wss://socket.india.delta.exchange
```

No private execution, order, deposit, withdrawal or transfer endpoint may be
bound. No API key with trading privileges may exist.

**Affects:** `ARCHITECTURE.md` §1–2; `SANDWICH_CONSTITUTION.md` Law 1 and Law 4.

---

### Q2 — Session and settlement boundaries

**Determination:** `RESOLVED`

Crypto trades **24/7/365**.

| Clock | Boundary | Purpose |
|---|---|---|
| Synthetic accounting epoch | 00:00 UTC daily (05:30 IST) | Ledger seal, risk-day reset, reporting |
| Option settlement | 08:00 UTC per expiry cycle (13:30 IST) | Expiry settlement/close |
| Perpetual funding | 00:00, 08:00, 16:00 UTC | Funding accrual |

No daily market close, no forced daily liquidation, no blanket overnight ban.
Options may be held to expiry; their settlement is mandatory. Perpetuals have no
expiry and accrue funding. Multi-day holds are permitted.

**Affects:** `ARCHITECTURE.md` §5; `SANDWICH_CONSTITUTION.md` Law 7.

---

### Q3 — Hunting cadence and volume

**Determination:** `RESOLVED`

The daily hunting target is **up to 50 paper trades per synthetic epoch** across
all 20 strategies. It is a ceiling, not a quota, and is strictly subordinate to
Layer 4. Sparse setups are reported honestly; synthetic quotes, fabricated fills
and low-conviction entries are prohibited.

**Affects:** `PROJECT_OVERVIEW.md` §6; `SANDWICH_CONSTITUTION.md` Law 6.

---

### Q4 — Fees, taxes and funding

**Determination:** `RESOLVED IN STRUCTURE; TIER/TDS SCOPE VERSIONED`

- Option taker: `min(0.0003 × notional_underlying, 0.10 × option_premium)`.
- Option maker: same cap; tier 2 may use `0.0002`.
- GST: 18% of exchange fees.
- TDS under Section 194S: 1% where applicable; scope/base versioned.
- 30% VDA: reporting note on gross positive P&L; not a net deduction.
- Perpetual funding: 00/08/16 UTC, included in equity.
- Slippage: `max(ceil(0.25 × spread), ceil(0.0020 × LTP))`, once in the fill.

Maker tier, TDS applicability/base and effective dates remain E1/E2.

**Affects:** `ARCHITECTURE.md` §9; ADR-004.

---

### Q5 — Regime classification

**Determination:** `RESOLVED`

Exactly six regimes with the deterministic G0–G7 waterfall.

- Lookback: 7 calendar days; **≤ 2,016 five-minute bars**.
- Warm-up: **160 bars** (≈ 13 h 20 min); 20 ATR-percentile samples.
- Calibration: percentile/relative measures (ATR percentile, BBW percentile,
  ADX, EMA slope) computed on BTC/ETH's own distribution.
- No non-crypto volatility index is used.
- `INSUFFICIENT_DATA` is a refusal, never a trading label.

**Affects:** `ARCHITECTURE.md` §10; `SANDWICH_CONSTITUTION.md` Law 3 and Law 4.

---

## PART B — OPEN CRYPTO PARAMETERS

### E1 — Exact Delta fee schedule

**Question:** What are the current maker/taker rates for BTC/ETH options and
perpetuals, the fee cap convention, and the effective date?

**Current position:** formula is fixed; rates are versioned configuration. The
baseline range is documented but not frozen.

**Blocks:** cost model, net P&L, risk equity, strategy comparison.

---

### E2 — TDS applicability and base

**Question:** For which paper derivative events does 1% Section 194S TDS apply,
and on what consideration base?

**Current position:** TDS is modelled as a conditional versioned charge. The
scope and base are not defaulted.

**Blocks:** tax reporting, net settlement, ledger reconciliation.

---

### E3 — L2 slippage calibration

**Question:** How should the depth-impact coefficient be calibrated for BTC and
ETH option books across expiries and strikes?

**Current position:** the formula is fixed; `impact_bps_e8` and depth windows are
versioned parameters.

**Blocks:** realistic fills in thin strikes.

---

### E4 — Mark/index divergence guard

**Question:** Is the 1.0% divergence / 5-second stale baseline correct for every
BTC/ETH contract and venue condition?

**Current position:** baseline veto guard is specified; calibration is open.

**Blocks:** oracle circuit breaker, risk sentinel tuning.

---

### E5 — Funding accrual convention

**Question:** What is the exact sign, rounding and settlement convention for each
perpetual contract's funding payment?

**Current position:** 8-hour cycle and formula are specified; sign convention is
venue-specific and open.

**Blocks:** perp hedge accounting, equity, risk checks.

---

### E6 — Contract metadata defaults

**Question:** What are the canonical BTC/ETH strike-width, tick-size, lot-size and
multiplier defaults for strategy construction when metadata is unavailable?

**Current position:** metadata is authoritative; no default is hard-coded. If
metadata is missing, the candidate is rejected.

**Blocks:** strategy width `W`, `L_max`, sizing.

---

### E7 — Multi-day hold and expiry settlement

**Question:** What is the exact settlement flow for an option held to expiry,
including auto-settlement, ledger posting and audit evidence? What happens if the
process is down at 08:00 UTC?

**Current position:** expiry settlement is mandatory; offline settlement recovery
is open.

**Blocks:** settlement worker, restart reconciliation.

---

### E8 — Crash reconciliation after SIGKILL

**Question:** If the process is killed between leg fills or during funding
accrual, what is the authoritative recovery procedure?

**Current position:** committed multi-leg bundles are atomic; uncommitted intent
and orphaned venue views are open.

**Blocks:** `POWER_ON` hydration, audit replay.

---

### E9 — Fragmented tick packets

**Question:** How are fragmented, duplicated, out-of-order or missing public tick
packets handled before a five-minute bar closes?

**Current position:** evaluation is idempotent per closed bar; fragment handling
and gap detection beyond the 5-second latency gate are open.

**Blocks:** ingestion gateway, bar builder.

---

### E10 — 30% VDA reporting

**Question:** How should the 30% VDA flat-tax provision be presented: gross
positive P&L only, per epoch, per contract, or per settlement currency?

**Current position:** reporting-only, not a net P&L deduction.

**Blocks:** tax report, dashboard, export.

---

### E11 — TAKE_BREAK disposition persistence

**Question:** What is the exact persistence and UI contract for `EXIT_NOW`,
`CONTINUE_AUTO_MANAGEMENT` and `TRANSFER_TO_MANUAL`, including override and
expiry behaviour?

**Current position:** specified in `ARCHITECTURE.md` §4.2; implementation is
pending.

**Blocks:** break enforcement, audit completeness, resumption.

---

### E12 — Net vega cap value

**Question:** What numeric crypto cap applies to `|net vega|` per underlying per
1.0 implied-vol point?

**Current position:** the gate is frozen in `RISK_MANAGEMENT.md`; an unset or
non-numeric cap is `FAIL-CLOSED`. No default is invented.

**Blocks:** Gate 7 authorization until the owner sets the versioned value.

---

## RESOLUTION PROTOCOL

For each open question the owner records:

1. the determination;
2. the date and rationale;
3. the exact specification document affected;
4. whether the answer is frozen or provisional;
5. the hash re-pin if a frozen document changed.

An answer is not resolved because code assumes it. Code follows the recorded
answer, never the reverse.

---

## BLOCKING RULE

- Implementation may proceed on frozen areas.
- No pending item may be implemented with a placeholder, default or guess.
- `make verify` and `make test` must continue to pass.
- If an implementation needs a pending item, work stops and the question moves to
  the owner.

---

## REGISTER

| ID | Topic | Status | Blocks |
|---|---|---|---|
| Q1 | Crypto venue and instruments | `RESOLVED` | — |
| Q2 | 24/7 epochs and settlement | `RESOLVED` | — |
| Q3 | 50-trade hunting ceiling | `RESOLVED` | — |
| Q4 | Fee/tax/funding structure | `RESOLVED` | — |
| Q5 | Regime model | `RESOLVED` | — |
| E1 | Delta rate schedule | `OPEN` | Cost model |
| E2 | TDS scope/base | `OPEN` | Tax reporting |
| E3 | Slippage calibration | `OPEN` | Fill realism |
| E4 | Divergence thresholds | `OPEN` | Oracle guard |
| E5 | Funding convention | `OPEN` | Perp accounting |
| E6 | Contract metadata defaults | `OPEN` | Width/sizing |
| E7 | Expiry settlement offline | `OPEN` | Settlement recovery |
| E8 | SIGKILL recovery | `OPEN` | Recovery |
| E9 | Tick fragmentation | `OPEN` | Ingestion |
| E10 | VDA reporting | `OPEN` | Tax report |
| E11 | Break disposition modal | `OPEN` | Break enforcement |
| E12 | Net vega cap value | `OPEN` | Gate 7 (unset = veto) |
