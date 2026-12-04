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
| ADR-009 | R-multiple hurdle and tiered candidate priority | Superseded by ADR-011 |
| ADR-010 | Depth-aware synthetic slippage | Accepted / locked |
| ADR-011 | Net-P&L outcomes and observational statistics | Classification superseded by ADR-012; observation/atomic-learning retained |
| ADR-012 | Economic R-multiple classifier and technical triggers | Accepted / locked |
| ADR-023 | Delta-first execution focus and candle assessment pathway | Accepted |
| ADR-024 | Out-of-scope backlog: explicitly not to be done | Accepted |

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

**Status:** Accepted — clarified by ADR-009 (10-step mechanics unchanged);
outcome classification superseded by ADR-011  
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

**Status:** Superseded by ADR-011 (2026-11-19). Retained for history only.
The R-band classification and statistical dispatch tiers described below are
**not** current behaviour.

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

---

## ADR-011 — NET-P&L OUTCOMES AND OBSERVATIONAL STATISTICS

**Status:** Superseded by ADR-012 for outcome classification (2026-11-19).
The observational-statistics, structural-eligibility and atomic-learning parts
remain in force.

### Context

The Constitution's Article VI §6.4 already defined an exact scratch as net
realized P&L equal to zero. Subsidiary documents had replaced that rule with an
R-multiple band and had ranked strategies by score and LCB before dispatch. That
made statistical diagnostics an autonomous trading control and allowed the
learning loop to drift from the supreme document. The learning update was also
not wired to any settlement path.

### Decision

1. **Outcome rule** — classify a closed parent trade from net realized P&L after
   every applicable cost:

   ```text
   net > 0   → WIN
   net < 0   → LOSS
   net == 0  → SCRATCH
   ```

   No R threshold, band or epsilon participates.

2. **R is diagnostic** — `R_i = net / R_plan` is stored as a nullable diagnostic.
   A missing or unusable `R_plan` never blocks classification.

3. **No statistical priority** — eligibility is the frozen structural set
   `{S_i | R_j ∈ eligible_regimes(S_i)}`. Dispatch order is registry order, then
   underlying. Score, sample count, LCB, win rate, variance and standard
   deviation never add, remove, reorder or suppress a candidate.

4. **Atomic learning** — `matcher.settle_parent` computes net realized P&L and
   updates the entry `(strategy, regime)` bucket plus one `score_events` row in
   the same transaction as the position close. `positions.metadata_json` stores
   the entry regime and optional `R_plan`.

5. **Fixed sizing** — one baseline structure per parent trade. Structural leg
   ratios declared by a strategy contract are part of that structure, not size
   scaling.

### Consequences

- The Constitution, `LEARNING_ENGINE.md`, `RISK_MANAGEMENT.md`,
  `ARCHITECTURE.md`, `PROJECT_OVERVIEW.md` and executable behaviour now agree.
- Fee-dragged micro-profits and micro-losses are counted honestly by sign.
- Negative buckets remain fully eligible and cannot be starved by ranking.
- The 10-win `+10` / 10-loss `−5` arithmetic and the 120-bucket isolation are
  unchanged.

---

## ADR-012 — ECONOMIC R-MULTIPLE CLASSIFIER AND TECHNICAL TRIGGERS

**Status:** Accepted / locked (2026-11-19)  
**Supersedes:** ADR-011 for outcome classification only.

### Context

ADR-011 classified a closed trade by the sign of net realized P&L. The owner
determined that sign-only classification lets exchange fees, GST, slippage and
micro-paisa/micro-cent drift trigger a +10 or −5 score event, which is not an
economic edge. The owner also directed that the frozen twenty structural
strategies be activated by technical entry triggers evaluated on one
synchronized five-minute snapshot.

### Decision

1. **R-multiple classifier** — a closed parent trade is classified from
   `R_i = net_realized_PnL / R_plan` with exact Decimal arithmetic:

   ```text
   WIN      if R_i >= +0.35
   SCRATCH  if -0.10 <= R_i < +0.35
   LOSS     if R_i < -0.10
   ```

   A missing or non-positive `R_plan` fails closed. The +10/−5 arithmetic,
   120-bucket isolation, no-retirement rule and observational status of
   win rate/LCB/sample size/variance are unchanged.

2. **Technical triggers** — `app/domain/triggers.py` maps every frozen strategy
   to a declarative trigger set adapted to 24/7 crypto. `app/domain/signals.py`
   builds one `MarketView` per closed five-minute bar from the 2,016-bar ring.
   A candidate requires **both** a trigger match and the frozen structural
   contract, then the seven Layer 4 gates.

3. **Crypto adaptations** — no IST session window or cash square-off; the
   synthetic day is 00:00 UTC; "0DTE" means nearest expiry within 24 hours; the
   epoch-open scalp uses 00:00–00:30 UTC; directional variants derive CALL/PUT
   from the frozen trigger only when no explicit direction is configured.

4. **Hydration** — on `POWER_ON`, fetch seven calendar days of BTC/ETH
   five-minute candles from the public REST adapter, hard-capped at 2,016 bars.
   Failure logs a warning, leaves the classifier in `INSUFFICIENT_DATA`, and
   retries on the next sweeper tick. No API key, private header or authenticated
   endpoint is used.

### Consequences

- Fee noise no longer promotes or demotes a bucket.
- The structural register and 120 buckets are preserved; only the trigger layer
  is added.
- The signal catalogue is pure and deterministic; it contains no backtesting,
  walk-forward or curve-fitting path.
- Article VI is re-pinned at `1.2.0-LOCKED`.

---

## ADR-013 — VERIFIED-CHAIN UNIVERSE, LIQUIDITY GATE AND HEDGE-ONLY PERPETUALS

**Status:** Accepted / locked (2026-11-19)  
**Supersedes:** ADR-012's BTC/ETH-only universe statement; the R-multiple
classifier is unchanged.

### Context

The owner asked whether the tradeable universe could expand beyond BTC and ETH
across a 30-asset watchlist. A public-feed audit of all 1,323 live Delta
Exchange India products (`DOC-SW-AUDIT-001`) established three facts:

1. options are listed only on BTC, ETH and XAUT — there is no altcoin chain;
2. fourteen watchlist underlyings have a perpetual, but a 6.4× liquidity cliff
   separates XRP (11.0M USD/day) from DOGE (1.72M USD/day), and only BTC, ETH,
   SOL and XRP clear 5M turnover, 1M OI and 5 bps spread;
3. the resolver enforced no liquidity test, so a one-lot wide quote was a valid
   candidate, and the adapter's prefix rule filed `ETHFIUSD` as `ETH`.

### Decision

1. **Universe register** — Article IV §4.5 is replaced by a pinned verified-chain
   register (Constitution Annex A). Options are authorised on BTC and ETH.
   Perpetuals are authorised as hedge or reference only on BTC, ETH, SOL and
   XRP. XAUT is deferred. The register changes only by owner amendment and pin.
2. **Liquidity Gate** — new §4.6 and `RISK_MANAGEMENT.md` §2B freeze L-1…L-7.
   Spread is measured against the underlying index (5 bps), not against the
   premium; expiry turnover/OI and leg OI are floors; a failing leg skips the
   parent and is never substituted.
3. **Variant B-0** — exactly 20 strategies and 120 buckets are preserved.
   Perpetual futures stay hedge-only; a standalone funding/basis book would
   require a separate amendment to Articles IV and V.
4. **Schema** — `DATABASE_SCHEMA.md` 3.2.0 registers the four underlyings in the
   `instruments`, `positions`, `market_candles` and `orders` CHECK constraints.
   Migration 003 rebuilds those four tables transactionally, preserving rows,
   indexes and triggers.
5. **Settlement** — the fixed 08:00 UTC assumption is withdrawn. Settlement is
   read from each instrument's `expiry_at`; BTC/ETH options settle at 12:00 UTC
   (17:30 IST) at ratification.
6. **Exact tokenisation** — `_underlying()` matches the exact register token.
   Prefix matching is prohibited.

### Consequences

- The option universe cannot grow until the venue lists another chain; the
  amendment authorises a procedure, not a market.
- Ten listed perpetuals remain explicitly unauthorised by Annex A.3.
- Perpetual execution and funding accrual are authorised but not wired; Gate 8
  is reserved and dormant until a funding-bearing leg can exist.
- Venue access remains public and read-only; no credential or private route is
  added.
- The Constitution is re-pinned at `1.3.0-LOCKED`, `RISK_MANAGEMENT.md` at
  `1.8.0-LOCKED`, `MARKET_REGIMES.md` at `1.1.0-LOCKED` and
  `DATABASE_SCHEMA.md` at `3.2.0-LOCKED`.

---

## ADR-013 — Directional intelligence is a shared layer, not a signal

**Status:** Accepted (2026-11-20, owner amendment 2.0.0).

The twenty triggers were evaluated in isolation and the engine could not explain
why it was idle. A shared layer now computes the full indicator set once per
closed bar and emits a six-state assessment, a signed score and the contributing
observations. It does not order. A strategy may use a documented subset of those
observations as an alternative entry, but the structural contract, Liquidity
Gate and all Sentinel gates remain mandatory. Rejected: a BUY-on-green /
SELL-on-red rule; it would manufacture trades and collapse the risk model.

## ADR-014 — Per-underlying dispatch replaces one global regime

**Status:** Accepted (2026-11-20).

The live audit found that only the primary symbol dispatched and that one regime
was applied to every underlying. BTC, ETH, SOL and XRP now have independent
rings, regimes, views and assessments. `regime_by_underlying` is passed to the
resolver; a bar for one underlying dispatches only that underlying's candidate
set. Rejected: keeping a global regime for determinism; it is deterministic but
wrong for every non-BTC asset.

## ADR-015 — Instrument classes are separate accounting systems

**Status:** Accepted (2026-11-20).

Options, perpetuals and spot do not share payoff assumptions. Options retain the
bounded multi-leg matcher; perpetuals use notional, margin, funding and
liquidation-distance metadata; spot uses cash plus inventory. A single "generic
instrument" abstraction was rejected because it silently applies option math to
linear positions. The venue capability matrix drives selection and reports
`NOT_AVAILABLE` / `NOT_AUTHORISED` honestly.

## ADR-016 — Signal identity is separate from trade identity

**Status:** Accepted (2026-11-20).

The old parent id was `strategy:underlying:direction:expiry`, so the second
opportunity in the same expiry was rejected as a duplicate forever. The fix is
two identities: `signal_key` for the original event (unique), and `trade_id`
derived from it. A repeated evaluation of the same closed bar is rejected; the
next bar is a legitimate new event. Rejected: a random UUID per attempt; it
would allow duplicate entries for the same event.

## ADR-017 — Capacity is a risk-bounded configurable, not a removed limit

**Status:** Accepted (2026-11-20).

The eight-position cap was a hard-coded bottleneck. Capacity is now 20 parents
(4 per strategy, 8 per underlying), but the increase is admissible only with
Gates 8–11: per-underlying concurrency, directional concentration, single-
underlying exposure and available cash. The portfolio snapshot is rebuilt before
each candidate and after each fill. Rejected: raising the cap alone; it would
allow a single underlying to consume the book.

## ADR-018 — Automatic exits are owned by the position manager

**Status:** Accepted (2026-11-20).

The entry scanner previously owned the only exit path (a time stop inside the
sweep), and only for positions with metadata expiry. Stop, target, trailing,
expiry settlement and risk-off now live in `app/engine/position_manager.py`,
which runs every sweep for every open parent. A position cannot remain open
because scanning stopped or the regime changed. Rejected: putting exits in the
strategy trigger; a regime change would strand the position.

---

## ADR-019 — Second public venue instead of a single-exchange engine

**Status:** Accepted (2026-11-20, amendment 3.0.0).

Binance public spot and USDⓈ-M futures are integrated read-only alongside Delta.
The shared normalized dataclasses keep the matcher/opportunity engine
venue-agnostic. Rejected: a per-venue execution engine, which would duplicate
risk and accounting logic.

## ADR-020 — Dynamic asset register, not a wider hard-coded enum

**Status:** Accepted.

The four-asset CHECK was replaced by `universe_assets` plus the runtime
register. Discovery registers only base assets present in verified venue
metadata. A random/unknown asset still fails code validation. Rejected:
enumerating 50 assets in SQL, which would fail on the next listing.

## ADR-021 — Internal wallet is a ledger, not an exchange claim

**Status:** Accepted.

`wallet_balances`/`wallet_ledger` are append-only internal accounting. Internal
transfers and conversions are auditable but never imply a real deposit,
withdrawal or exchange balance. Consolidated INR valuation uses verified marks
and the statutory rate.

## ADR-022 — Promotion is evidence-gated but never automatic

**Status:** Accepted.

Strategy-instrument combinations need 30+ observations, 5+ days, positive
after-cost expectancy, OOS evidence and a Bonferroni-style z threshold. Passing
sets a diagnostic lifecycle flag only; sizing, eligibility and Sentinel remain
untouched.

## ADR-023 — Delta-First Execution Focus and Candle Assessment Pathway

**Status:** Accepted (2026-11-20, owner instruction).

Execution priority is focused on Delta Exchange India. The initial active
trading universe comprises Delta's verified options (BTC, ETH), perpetuals
(BTCUSD, ETHUSD, SOLUSD, XRPUSD), and spot pairs (BTC_INR, ETH_INR, SOL_INR,
XRP_INR). Directional candle assessment directly suggests and dispatches paper
candidates when 5m closed-bar trend is recognized, with perpetual and spot
execution fallbacks when option ladders are illiquid. Trades accumulate forward
experience (+10 on win, -5 on loss) to evaluate empirical promotion/demotion.
All execution remains paper-only against live public order books prior to any
live-routing amendment.


## ADR-024 — Out-of-Scope Backlog: Explicitly Not To Be Done

**Status:** Accepted (2026-11-20, owner instruction).

The following items were removed from the active pending backlog. They are
**NOT TO BE DONE** under the current owner scope. Existing code, documentation
or tests touching them may remain as historical or defensive behaviour, but no
further implementation, verification or operational evidence is owed for them.

| Removed item | Decision |
|---|---|
| Binance options integration | **NOT TO BE DONE.** No public Binance options adapter, chain discovery or execution path will be added. |
| Cross-quote spot pairs such as ETHBTC | **NOT TO BE DONE.** Multi-base inventory accounting will not be implemented; these products remain explicitly filtered. |
| Full eligible-universe continuous evaluation of all ~2,360 persisted products | **NOT TO BE DONE.** The dynamic, ranked active universe (up to the configured cap) is the supported operating model. |
| Assessing every discovered instrument | **NOT TO BE DONE.** Discovery is broader than the actively assessed universe by design. |
| Proving 50 actual entries in a live market session | **NOT TO BE DONE.** The deterministic 50-entry/51-block acceptance test remains the required proof; no live-session quota evidence is required. |
| Post-follow-up live evidence for every runtime tuning change | **NOT TO BE DONE.** Deterministic tests and doctrine verification are the required gate for the out-of-scope runtime items. |
| Binance dated-futures execution | **NOT TO BE DONE.** Dated futures may remain discovered/persisted/classified, but no execution or exit evidence is required. |
| Full per-exchange rate-limit budgets, controlled concurrency and complete retry coverage | **NOT TO BE DONE.** Existing retry/backoff and circuit-breaker behaviour is sufficient for the current Delta-first paper scope. |
| Runtime proof of periodic new-listing refresh | **NOT TO BE DONE.** Periodic discovery remains implemented; no dedicated live-listing acceptance evidence is required. |
| Full multi-exchange execution evidence in one session | **NOT TO BE DONE.** Multi-venue capability is retained; a single-session evidence campaign across every venue is not required. |

**Consequence.** The active backlog is limited to native INR spot accounting and
INR-ledger reconciliation. The 50-entry capacity remains a deterministic
acceptance requirement, not a live-session target. No risk gate, Sentinel rule,
paper-only isolation or strategy identity is changed by this ADR.
