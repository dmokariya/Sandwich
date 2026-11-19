# SANDWICH — OPEN QUESTIONS

**Document ID:** `DOC-SW-OQ-001`  
**Version:** `5.0.0-LOCKED`  
**Status:** `FROZEN SCOPE — OWNER VALUES REQUIRED FOR LISTED PARAMETERS`  
**Phase:** `0.2.0-INIT`

No unresolved item may be inferred, defaulted or coded by an agent. A resolved
item is recorded with its determination and the specification it changed.

---

## PART 0 — OWNER DETERMINATIONS (E1–E6, 2026-11-19)

The owner's Phase 2 baseline is recorded below. The E1–E6 labels in that memo
are distinct from the older OQ E-numbers; this table maps them explicitly.

| Owner ID | Determination | Maps to |
|---|---|---|
| OD-E1 | `_micro_usdt` primary contract ledger (10^6); `_paise` for INR; explicit optional `fx_conversions` | Ledger/schema |
| OD-E2 | Tier 1 taker 0.03% of notional, capped at 10% premium; Tier 1 maker 0.03% | OQ E1 |
| OD-E3 | 1% TDS reserve on gross positive transfer settlements; out-of-band, excluded from margin; net capital reported post-TDS | OQ E2 |
| OD-E4 | Net vega cap 5,000,000 micro-USDT (5.00 USDT) per 1.0 vol point, test baseline; unset = fail-closed | OQ E12 |
| OD-E5 | Contract multiplier from instrument metadata; test fallbacks BTC 0.001, ETH 0.01; missing production metadata = veto | OQ E6 |
| OD-E6 | PowerStation `POST /api/power/state`, loopback-only, same State Sentinel and power guard | ADR-008 |

These are frozen as owner amendments. They do not authorise Phase 2 code or
migrations until the owner explicitly says “proceed”.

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
| Option settlement | The instrument's published expiry (BTC/ETH 12:00 UTC / 17:30 IST at ratification) | Expiry settlement/close |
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

**Determination:** `RESOLVED` by OD-E2

Tier 1 taker: `min(0.0003 × notional_underlying, 0.10 × option_premium)`.
Tier 1 maker: same formula and cap. Tier 2 maker `0.0002` is available only by an
explicit versioned schedule. Effective dates are operational metadata, not a
formula change.

**Blocks:** none; cost model is unlocked for Phase 2 implementation.

---

### E2 — TDS applicability and base

**Determination:** `RESOLVED` by OD-E3

A 1% Section 194S reserve applies to gross positive transfer settlements where
applicable. It is held in a separate `TDS_RESERVE` bucket, excluded from margin
and buying power. Net realized paper capital is reported post-TDS. The 30% VDA
rate remains an external reporting note and is not deducted from net trading
P&L.

**Blocks:** none for the reserve contract; exact applicability remains a versioned
schedule value.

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

**Determination:** `RESOLVED` by OD-E5

Instrument metadata is authoritative. Deterministic test fixtures may use BTC
`0.001` and ETH `0.01` contract multipliers. A production candidate with missing
or invalid metadata is `VETO`; the fallback never overrides a live instrument
specification.

**Blocks:** none; width, `L_max` and sizing read metadata.

---

### E7 — Multi-day hold and expiry settlement

**Question:** What is the exact settlement flow for an option held to expiry,
including auto-settlement, ledger posting and audit evidence? What happens if the
process is down at the instrument's expiry time?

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

**Determination:** `RESOLVED` by OD-E4

`MAX_NET_VEGA_MICRO_USDT_PER_VOL_POINT = 5,000,000` (5.00 USDT) per 1.0 vol point
is the frozen test baseline. It is a versioned risk parameter; if unset or
non-numeric, Gate 7 remains `FAIL-CLOSED`.

**Blocks:** none; candidate evaluation is unlocked in Phase 2.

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
| E1 | Delta rate schedule | `RESOLVED` | — |
| E2 | TDS scope/base | `RESOLVED` | — |
| E3 | Slippage calibration | `OPEN` | Fill realism |
| E4 | Divergence thresholds | `OPEN` | Oracle guard |
| E5 | Funding convention | `OPEN` | Perp accounting |
| E6 | Contract metadata defaults | `RESOLVED` | — |
| E7 | Expiry settlement offline | `OPEN` | Settlement recovery |
| E8 | SIGKILL recovery | `OPEN` | Recovery |
| E9 | Tick fragmentation | `OPEN` | Ingestion |
| E10 | VDA reporting | `OPEN` | Tax report |
| E11 | Break disposition modal | `OPEN` | Break enforcement |
| E12 | Net vega cap value | `RESOLVED` | — |
