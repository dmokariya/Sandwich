# SANDWICH — OPEN QUESTIONS

**Document ID:** `DOC-SW-OQ-001`  
**Version:** `2.0.0-DRAFT`  
**Status:** `Q1–Q5 RESOLVED; EDGE QUESTIONS OPEN`  
**Phase:** `0.1.1-INIT`

No unresolved item may be inferred, defaulted or coded by an agent. A resolved
item is recorded with its determination and the specification it changed.

---

## PART A — RESOLVED BASELINE (2026-11-19)

### Q1 — Asset class and venue

**Determination:** `RESOLVED`

NSE indices **NIFTY 50, BANKNIFTY and FINNIFTY**, European-style cash-settled
index options (`CE` / `PE`), accessed through **read-only Zerodha Kite endpoints**.

Read-only means no order placement, modification or cancellation capability may
exist.

**Affects:** `ARCHITECTURE.md` §1, §11; `SANDWICH_CONSTITUTION.md` Law 1 and Law 7.

---

### Q2 — Session boundaries

**Determination:** `RESOLVED`

Discrete intraday session, **09:15–15:30 IST**:

| IST | Event |
|---|---|
| 08:30–09:00 | Instrument-master sync and warm-up |
| 09:15 | Market open |
| 14:45 | Hard entry blackout |
| 15:15 | Mandatory terminal square-off |
| 15:20 | Zero-open-positions assertion |
| 15:30 | Ledger lock and daily seal |

Zero overnight positions.

**Affects:** `ARCHITECTURE.md` §5; `SANDWICH_CONSTITUTION.md` Law 7.

---

### Q3 — Hunting cadence and volume

**Determination:** `RESOLVED`

**50 paper trades per day** is a hunting ceiling, never a forced quota. Risk veto
precedence is absolute. Sparse setups are reported honestly; no synthetic quotes
or fabricated fills.

**Affects:** `PROJECT_OVERVIEW.md` §4; `SANDWICH_CONSTITUTION.md` Law 6.

---

### Q4 — Statutory costs and commissions

**Determination:** `RESOLVED`

| Component | Baseline |
|---|---|
| Brokerage | 2,000 paise per executed leg |
| STT (options premium, sell side) | 0.0010 |
| Exchange fee | 0.0003503 of premium turnover |
| SEBI turnover fee | 0.000001 |
| Stamp duty (buy side) | 0.00003 |
| GST | 18.0% of (brokerage + exchange + SEBI) |
| Slippage | max(ceil(0.25 × spread), ceil(0.0020 × LTP)) |

Rates are versioned; `cost_model_version` is stored per order, position and trade.
Slippage is applied once inside the fill, never as a friction line.

**Affects:** `ARCHITECTURE.md` §9; ADR-004.

---

### Q5 — Regime classification model

**Determination:** `RESOLVED`

Exactly six regimes with the deterministic G0–G7 waterfall, 160-bar warm-up and
seven-calendar-day cap. `INSUFFICIENT_DATA` is a refusal, never a trading label.

**Regimes:** `REG-01` strong bull, `REG-02` strong bear, `REG-03` low-vol range,
`REG-04` high-vol range, `REG-05` expansion breakout, `REG-06` contraction squeeze.

**Affects:** `ARCHITECTURE.md` §10; `SANDWICH_CONSTITUTION.md` Law 3 and Law 4.

---

## PART B — OPEN EDGE QUESTIONS

### E1 — Slippage under severe liquidity contraction

**Question:** When the quoted spread is wide, depth is thin, or the book is
one-sided, does the current slippage formula still apply, or does the engine veto
the fill?

**Current position:** the baseline formula is mandatory for normal books; severe
contraction behaviour is `PENDING_REVIEW`.

**Blocks:** paper matching under stressed liquidity; any claim of realistic fills
in illiquid strikes.

**Must not be defaulted:** a “reasonable” multiplier or a silent no-fill.

---

### E2 — Crash reconciliation after SIGKILL mid-trade

**Question:** If the process is killed between leg fills, what is the authoritative
recovery procedure? Which partial state is rolled back, adopted as manual, or
squared off at the next session?

**Current position:** multi-leg writes are atomic, so a committed parent must be
complete; the recovery policy for an uncommitted intent and an orphan broker-side
view is `PENDING_REVIEW`.

**Blocks:** restart reconciler, `POWER_ON` hydration, audit replay.

**Constraints:** the terminal predicate `status <> 'CLOSED'` applies; no position
may be silently discarded.

---

### E3 — Kite tick packet fragmentation and gaps

**Question:** How are fragmented, out-of-order, duplicated or missing tick packets
handled before a 5-minute bar is closed?

**Current position:** evaluation is idempotent per closed bar; fragment handling,
gap fill and stale-feed detection beyond the 5.0-second latency gate are
`PENDING_REVIEW`.

**Blocks:** ingestion gateway, bar builder, `INSUFFICIENT_DATA` circuit breaker.

**Prohibited:** fabricating a bar to preserve a cadence.

---

### E4 — FINNIFTY contract conventions

**Question:** What are the FINNIFTY strike width unit, lot size, tick size and
expiry conventions for the strategy width `W`?

**Current position:** NIFTY uses 100 points and BANKNIFTY 200 points. FINNIFTY is
not yet fixed, so FINNIFTY strategies cannot compute a width-dependent `L_max`.

**Blocks:** FINNIFTY eligibility, vertical/condor/butterfly construction.

---

### E5 — Discretionary trigger terms

**Question:** Which exact definitions govern the remaining prose triggers?

- STRAT-20 “tick surge > 3× baseline” — baseline window and unit;
- “preceding 5-minute swing high/low” — pivot width;
- “bullish/bearish reversal candle” — accepted candle shapes;
- “stalling” and “trend exhaustion” — numeric thresholds;
- “highest combined open interest strike” — snapshot time and aggregation rule.

**Current position:** `PENDING_REVIEW`.

**Blocks:** deterministic entry/exit evaluation for the affected strategies.

---

### E6 — TAKE_BREAK disposition persistence and UI

**Question:** What is the exact persistence and modal contract for
`EXIT_NOW`, `CONTINUE_AUTO_MANAGEMENT` and `TRANSFER_TO_MANUAL`, including
override and expiry behaviour?

**Current position:** specified in `ARCHITECTURE.md` §4.2; implementation is
`PENDING IMPLEMENTATION`.

**Blocks:** break-mode enforcement, audit completeness, resumption.

---

### E7 — Multi-leg fill when one leg is unavailable

**Question:** If one leg of a 2- or 4-leg structure has no executable depth, does
the engine reject the entire trade, retry the basket, or fill the available legs
and hedge?

**Current position:** atomicity law requires all-or-nothing at the transaction
boundary; the retry/backoff policy and fill-attempt limit are `PENDING_REVIEW`.

**Blocks:** paper matching, partial-fill semantics, audit events.

**Prohibited:** exposing a partial structure as an open trade.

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
| Q1 | Asset class and venue | `RESOLVED` | — |
| Q2 | Session boundaries | `RESOLVED` | — |
| Q3 | Hunting cadence | `RESOLVED` | — |
| Q4 | Costs and commissions | `RESOLVED` | — |
| Q5 | Regime model | `RESOLVED` | — |
| E1 | Severe-liquidity slippage | `OPEN` | Fill realism |
| E2 | SIGKILL reconciliation | `OPEN` | Recovery |
| E3 | Tick fragmentation | `OPEN` | Ingestion |
| E4 | FINNIFTY conventions | `OPEN` | Width-dependent strategies |
| E5 | Discretionary triggers | `OPEN` | Determinism |
| E6 | Break disposition modal | `OPEN` | Break enforcement |
| E7 | Multi-leg unavailable leg | `OPEN` | Atomic execution |
