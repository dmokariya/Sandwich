# SANDWICH — DECISIONS

**Document ID:** `DOC-SW-DEC-001`  
**Version:** `5.2.0-LOCKED`  
**Status:** `PERMANENT — CRYPTO OPTIONS FREEZE`  
**Phase:** `0.3.0-INIT`

Architectural Decision Records are append-only. This freeze replaces the prior
crypto-baseline ADR register with ten binding decisions.

| ADR | Title | Status |
|---|---|---|
| ADR-001 | Local identity and fixed port 6262 | Accepted |
| ADR-002 | Paper-only public-data isolation and no backtesting | Accepted |
| ADR-003 | Seven-calendar-day crypto horizon | Accepted |
| ADR-004 | Fixed 20 × 6 matrix and 120 buckets | Accepted |
| ADR-005 | Pure +10 / −5 experience scoring | Accepted |
| ADR-006 | Crypto fees, funding and integer settlement | Accepted |
| ADR-007 | Risk sentinel, holding horizons and fail-closed freeze | Accepted |
| ADR-008 | PowerStation inbound state webhook | Accepted — implemented |
| ADR-009 | R-multiple hurdle and tiered candidate priority | Accepted / locked |
| ADR-010 | Depth-aware synthetic slippage | Accepted / locked |

---

## ADR-001 — LOCAL IDENTITY AND FIXED PORT 6262

**Status:** Accepted  
**Supersedes:** all prior port/identity notes

### Decision

- Application identity: `Sandwich` / `sandwich` / `SANDWICH`.
- Bind only `127.0.0.1:6262`.
- `APP_PORT` must equal `6262`; any other value is refused.
- A busy port is a hard exit; no fallback and no second instance.
- The process is a foreground local daemon managed by PowerStation.
- No inherited data, database or commit history is part of the application.

### Consequences

- Dashboard, health probes, smoke tests and future callbacks use 6262.
- The zero-CPU `POWER_OFF` state never opens a socket or retry loop.
- Port drift and identity residue are release-blocking.

---

## ADR-002 — PAPER-ONLY PUBLIC-DATA ISOLATION AND NO BACKTESTING

**Status:** Accepted  
**Supersedes:** all prior venue-scope notes

### Decision

- Delta Exchange India public REST and WebSocket data only.
- No private execution, order submission, deposit, withdrawal or transfer
  endpoint.
- No API key or secret with trading or transfer privilege.
- No backtesting, forward testing, walk-forward, curve-fitting, synthetic
  optimization or genetic/grid search.
- Learning is live-forward paper experience only.
- Unbounded and naked short options are prohibited; every structure is
  defined-risk with `0 < R_plan ≤ R_contract < ∞`.

### Consequences

- Public feed ingestion is read-only by construction.
- A forbidden credential or private endpoint is a boot/CI failure.
- Strategy merit is learned only from realized forward outcomes.

---

## ADR-003 — SEVEN-CALENDAR-DAY CRYPTO HORIZON

**Status:** Accepted  
**Supersedes:** prior lookback notes

### Decision

- Maximum history: 7 calendar days = 168 hours.
- At five-minute resolution: **2,016 bars**.
- Warm-up: **160 consecutive bars**.
- Ingest rejects older rows; a SQL horizon guard and epoch purge remove expired
  bars.
- Forming bars are prohibited.
- Evaluation is idempotent per `(instrument_symbol, candle_open_at)`.
- No runtime flag may extend the window.

### Consequences

- The database and memory are architecturally unable to serve older data.
- Below 160 bars, the classifier returns `INSUFFICIENT_DATA`.
- No historical archive or bulk store may exist.

---

## ADR-004 — FIXED 20 × 6 MATRIX AND 120 BUCKETS

**Status:** Accepted  
**Supersedes:** prior strategy-count notes

### Decision

- Exactly 20 distinct BTC/ETH option strategies.
- Exactly 6 canonical regimes.
- Exactly 120 isolated `(strategy, regime)` buckets.
- Zero cross-contamination, pooling or normalization.
- Entry regime is immutable for the trade's lifetime.
- No runtime add, remove, retire or replace.
- Perpetual futures are reference/hedge only, never a standalone strategy.

### Consequences

- Registry count must equal 20 and bucket count must equal 120.
- A negative score never removes a strategy.
- Strategy identity and payoff distinctness are review-gated.

---

## ADR-005 — PURE +10 / −5 EXPERIENCE SCORING

**Status:** Accepted — clarified by ADR-009 (10-step mechanics unchanged)  
**Supersedes:** all prior scoring notes

### Decision

- Bucket registers: `wins_counter` (0…9), `losses_counter` (0…9),
  `experience_score`, `total_promotions`, `total_demotions`.
- 10th win: score `+10`, win counter wraps to 0, loss counter untouched.
- 10th loss: score `−5`, loss counter wraps to 0, win counter untouched.
- Exact scratch: neither counter changes; score unchanged.
- Each closed parent trade writes one immutable `score_events` row with unique
  `trade_id`.
- Parent close, bucket update and score event commit in one `BEGIN IMMEDIATE`
  transaction.
- No strategy retirement at any score.

### Consequences

- Scoring is atomic and replay-safe.
- Floating-point epsilon is never used for scratch detection.
- Layer 3 diagnostics cannot alter score or size.

---

## ADR-006 — CRYPTO FEES, FUNDING AND INTEGER SETTLEMENT

**Status:** Accepted  
**Supersedes:** all prior fee schedules

### Decision

- Taker: `min(0.0003 × notional_underlying, 0.10 × option_premium)`.
- Maker: Tier 1 `min(0.0003 × notional_underlying, 0.10 × option_premium)`;
  tier 2 `0.0002` only by explicit schedule.
- GST: `0.18 × exchange_fee`.
- TDS: 1% reserve on gross positive transfer settlement where applicable,
  held out-of-band and excluded from margin.
- Primary contract ledger: `_micro_usdt`; INR uses `_paise`; every bridge is an
  explicit `fx_conversions` row.
- 30% VDA: external reporting note on gross positive P&L; not a net deduction.
- Slippage:
  `max(ceil(0.25 × spread), ceil(0.0020 × LTP))`, applied once in the fill.
- Funding: `round(notional × funding_rate_e8 / 10^8)` at 00/08/16 UTC.
- Integer scales: `_paise`, `_micro_usdt`, `_satoshi`.
- No `REAL` money column; fixed-point decimal with `ROUND_HALF_UP`.
- `cost_model_version` is stored on every order, position and trade.

### Consequences

- Fee/tax ambiguity is versioned, not hard-coded.
- Slippage cannot be double-charged.
- Tax reporting and net P&L are separate outputs.

---

## ADR-007 — RISK SENTINEL, HOLDING HORIZONS AND FAIL-CLOSED FREEZE

**Status:** Accepted  
**Supersedes:** all prior risk-limit notes

### Decision

The seven pre-trade gates are frozen:

1. Daily net loss ≤ 5.0% of start-of-epoch equity.
2. Trailing drawdown ≤ 10.0%.
3. Margin utilisation ≤ 80.0%.
4. `|net delta| ≤ 2.50` normalized contracts per underlying.
5. ≤ 8 concurrent parents; ≤ 2 per strategy.
6. Aggregate `R_contract` ≤ 35.0% of equity per underlying.
7. Net vega ≤ `5,000,000` micro-USDT per 1.0 vol point (owner test baseline);
   unset cap = `FAIL-CLOSED`. Mark/index divergence > 1.0% or stale > 5 seconds
   = veto.

The mandatory maximum holding horizon is:

| Family | Max hold |
|---|---|
| Scalp | 30 minutes |
| Momentum | 4 hours |
| Directional spread | 8 hours |
| Range / theta | 12 hours |
| Volatility event | 4 hours |
| Calendar | 72 hours or near-expiry settlement |

All non-calendar families exit by `min(family cap, expiry − 15 minutes)`.

The 50-trade daily target is a hunting ceiling subordinate to every gate.

### Consequences

- A missing, stale or NaN risk input is a veto.
- No gate may be disabled by configuration.
- No forced trade, synthetic quote or fabricated fill is permitted.
- `POWER_OFF` remains refused while any position is non-`CLOSED`.

---

## ADR-008 — POWERSTATION INBOUND STATE WEBHOOK

**Status:** Accepted — implemented in Phase 2 Step 3  
**Date:** 2026-11-19  
**Supersedes:** none

### Context

PowerStation needs a stable local control contract to start, stop and inspect
Sandwich without bypassing the State Sentinel or the terminal-position guard.

### Decision

1. Add loopback-only `POST /api/power/state` on `127.0.0.1:6262`.
2. Payload:

   ```json
   {"target_state": "POWER_ON | POWER_OFF",
    "source": "POWERSTATION",
    "timestamp_utc": "2026-11-19T12:15:00Z"}
   ```

3. The endpoint calls the same State Sentinel transition path as the dashboard;
   there is no second state authority.
4. `POWER_OFF` is refused with `409` while any position has
   `status <> 'CLOSED'`; `trg_power_off_guard` remains the database backstop.
5. Request body is capped, JSON-object-only and loopback-only.
6. Every accepted transition writes `constitutional_audit_log` with the source
   and normalized timestamp.
7. No credential, token or remote caller is accepted.
8. The existing dashboard endpoint remains; PowerStation uses the canonical
   `/api/power/state` contract.

### Consequences

- PowerStation can drive lifecycle without a new privileged path.
- The webhook cannot weaken the power guard.
- The contract is implemented in Phase 2 Step 3; resource teardown runs on
  `POWER_OFF`.


---

## ADR-009 — R-MULTIPLE HURDLE AND TIERED CANDIDATE PRIORITY

**Status:** Accepted / locked  
**Date:** 2026-11-19  
**Supersedes:** the proposed 5-step modulo and hard `score >= 0` gate

### Context

Crypto option payoffs are asymmetric: high-win-rate credit structures can be
wiped out by a single tail loss, and fee-dragged micro-profits are not evidence
of edge. A naive `Net P&L > 0` counter conflates these cases.

A proposed 5-step modulo with fractional scores and a hard `score >= 0`
execution gate was rejected. It would have violated Article VI's integer
`0…9` counters and created an unrecoverable absorbing state for negative
buckets.

### Decision

1. **R-multiple outcome hurdle** — classify every closed parent trade after all
   fees, GST, slippage-in-fill, funding and the 1% TDS reserve:

   ```text
   WIN      if R_i >= +0.35
   SCRATCH  if -0.10 <= R_i < +0.35
   LOSS     if R_i < -0.10
   ```

2. **Strict Article VI score** — keep pure integer scoring:
   - 10th qualifying win: `+10`, `wins_counter = 0`;
   - 10th qualifying loss: `−5`, `losses_counter = 0`;
   - counters `0…9`; no half-points, floats or schema change.

3. **Tiered priority, not a hard gate**:
   - Tier 1: `experience_score > 0`, `n >= 5`, `LCB_0.95 > 0`;
   - Tier 3: `experience_score < 0` or (`n >= 5` and `LCB_0.95 <= 0`);
   - Tier 2: all remaining discovery/neutral buckets.

   Classification precedence is Tier 1 → Tier 3 → Tier 2. Dispatch precedence is
   Tier 1 → Tier 2 → Tier 3. Tier 3 may execute when higher tiers have no matching
   setup, subject to every Layer 4 gate.

4. **Zero-retirement guarantee** — a negative bucket remains eligible for Tier 3
   recovery. A hard `score >= 0` veto is prohibited.

5. **Layer separation** — score and LCB rank candidates; Layer 4 remains the only
   execution veto; Layer 3 never changes size or culls a strategy.

### Consequences

- Friction noise and asymmetric tail wipes no longer promote a bucket.
- The 10-win / 10-loss constitutional trajectory is preserved exactly.
- No schema or code mutation is required by this ADR.
- Negative buckets can recover through forward Tier 3 trades.


---

## ADR-010 — DEPTH-AWARE SYNTHETIC SLIPPAGE

**Status:** Accepted / locked  
**Date:** 2026-11-19  
**Supersedes:** the static spread/LTP slippage formula

### Context

Crypto option books can be thin at non-ATM strikes. A static fraction of the
spread or LTP does not penalize walking into a hollow L2 book.

### Decision

Use the L2 depth-aware formula:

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
- The floor is 20 bps of LTP.
- All components are integer `_micro_usdt` with ceiling division.
- Buy fill = best ask + slippage; sell fill = max(1, best bid − slippage).
- The result is applied once, inside the fill, never as a friction line.

### Consequences

- Thin books and large multi-leg orders receive realistic impact penalties.
- The old `0.25 × spread` / `0.0020 × LTP` static formula is retired.
- The old `0.0010 × mark` floor and `impact_bps_e8` coefficient are retired.
- `RISK_MANAGEMENT.md`, `ARCHITECTURE.md` and `LEARNING_ENGINE.md` are reconciled
  to this single formula.
