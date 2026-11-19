# SANDWICH — CONSTITUTION

**Document ID:** `DOC-SW-CONST-001`  
**Version:** `1.0.0-DRAFT`  
**Status:** `OWNER BASELINE — PENDING RATIFICATION`  
**Phase:** `0.1.1-INIT — RESOLVED ARCHITECTURAL BASELINE`

This document is the supreme law of Sandwich. On ratification it is frozen and
hash-pinned in `protected.manifest.json`. Any code, strategy, schedule or
calculation that contradicts it is an architectural regression.

---

## PREAMBLE

Sandwich is a deterministic, local paper-execution engine for Indian index
options. It consumes read-only market data, evaluates a fixed matrix of twenty
strategies across six regimes, and simulates execution with integer-paise
accounting. It cannot send a live order.

The quantitative baseline is now resolved: venue, session, cadence, costs,
strategy count, regime count, scoring and risk limits are fixed below. Discretion
that remains is listed in `OPEN_QUESTIONS.md`, not invented in code.

---

## LAW 1 — STRICT PAPER ISOLATION

**1.1** Sandwich is a simulated paper environment only.

**1.2** Market data is read-only. Only read-only Kite endpoints may be bound.

**1.3** No order-placement, modification, cancellation or submission endpoint may
exist. No broker write credential, signing routine or live-trading flag may be
present, including in disabled code.

**1.4** The paper execution engine records hypothetical fills; it has no network
path to an exchange.

**1.5** Any proposal to add live capability is a constitutional amendment, never a
configuration change.

---

## LAW 2 — ZERO BACKTESTING

**2.1** Backtesting, forward testing, walk-forward optimisation, historical
curve-fitting, hyper-parameter search and retroactive parameter fitting are
prohibited.

**2.2** A module with those capabilities may not be merged even if disabled.

**2.3** Learning is forward-only. Outcomes are recorded for the experience
scorecard after a trade closes; they are never used to refit historical signals.

**2.4** No bulk historical candle store may exist beyond the Law 3 window.

---

## LAW 3 — SEVEN-CALENDAR-DAY MARKET MEMORY

**3.1** The inviolable lookback boundary is **seven calendar days** before the
evaluation timestamp (UTC), equivalently **at most 375 five-minute bars**.

**3.2** The canonical bar is five minutes. A full session is 75 bars. Warm-up is
**160 bars**; until 160 bars and at least 20 ATR-percentile samples exist, the
classifier returns `INSUFFICIENT_DATA` and blocks new entries.

**3.3** The boundary is enforced in memory before indicator evaluation and in
SQLite for persisted candles. It is not an environment variable, strategy input or
runtime toggle.

**3.4** No forming bar may be read. Evaluation is idempotent per
`(underlying_symbol, candle_open_at)`.

**3.5** A window that exceeds the cap is refused and audited. Silent truncation,
extrapolation and substitution are prohibited.

---

## LAW 4 — FIXED TWENTY-BY-SIX MATRIX

**4.1** Exactly **twenty (20)** strategies and exactly **six (6)** regimes exist.

**4.2** The learning matrix is exactly **20 × 6 = 120 isolated buckets**. There is
no pooling, cross-normalisation or cross-averaging.

**4.3** No runtime addition, removal, retirement or replacement of a strategy or
regime is permitted. A negative score never culls a strategy.

**4.4** The normative strategy contracts and regime waterfall are in
`ARCHITECTURE.md`. Every strategy is defined-risk; naked short options are
prohibited.

**4.5** A trade is attributed irrevocably to the regime active at entry. Later
regime changes are observational metadata and never reassign the bucket.

---

## LAW 5 — INTEGER ACCOUNTING

**5.1** All balances, margins, P&L, fees, premiums and risk values are stored as
integer paise in columns named `*_paise`.

**5.2** `REAL`, `FLOAT` and `DOUBLE` are banned from financial columns. No `REAL`
column may exist in the ledger schema.

**5.3** In-memory money uses fixed-point decimal arithmetic, quantised to whole
paise with `ROUND_HALF_UP`. Floating point is permitted only at the terminal
rendering boundary.

**5.4** Every friction component is computed in decimal, rounded to paise, then
summed. Net P&L is an integer difference.

**5.5** Timestamps are ISO-8601 UTC; session logic converts to IST explicitly.

---

## LAW 6 — SENTINEL HEGEMONY

**6.1** Layer 4 Risk Sentinel holds an unconditional veto over every candidate,
paper order, quota and learning recommendation.

**6.2** Risk authority is out-of-band: strategy and scoring code cannot invoke,
edit, queue past or reinterpret a veto.

**6.3** The resolved limits are:

| Check | Limit |
|---|---|
| Daily portfolio net loss | ₹25,000 = `2,500,000` paise |
| Trailing drawdown | 10.0% of high-water equity |
| Margin utilisation | ≤ 80.0%; ≥ 20.0% cash buffer |
| Concurrent positions | ≤ 8 portfolio; ≤ 2 per strategy |
| Net directional delta | ≤ 2.50 normalised lots per underlying |
| Aggregate tail risk | ≤ 35.0% of equity per underlying |
| Net vega | ≤ ₹5,000 per 1.0% IV move |
| India VIX circuit breaker | > +15.0% intraday or > 28.0 → halt |
| 5-minute ATR breaker | > 99th percentile of 7-day distribution → suspend single-leg directional entries |

**6.4** A missing, failed or indeterminate risk verdict means **no entry**.

**6.5** Risk veto precedence is absolute:

```text
Layer 4 risk veto  >  daily 50-trade hunting target
```

The 50-trade target is a hunting ceiling, never a forced quota. Sparse setups are
reported honestly; synthetic quotes and fabricated fills are prohibited.

**6.6** Every verdict is append-only and recorded before dependent execution.

---

## LAW 7 — STRICT INTRADAY LIFECYCLE

**7.1** Venue and universe: NSE indices **NIFTY 50, BANKNIFTY and FINNIFTY**,
European-style cash-settled index options (`CE`/`PE`) accessed through read-only
Zerodha Kite data.

**7.2** Session (IST):

| Time | Action |
|---|---|
| 08:30–09:00 | Instrument-master sync, cache warm-up, read-only auth check |
| 09:15 | Market open; evaluation begins once the 160-bar contract is met |
| 09:15–14:45 | Entry window |
| **14:45** | Hard entry blackout; no new candidate is evaluated |
| **15:15** | Mandatory terminal square-off of every open paper position |
| 15:20 | Integrity assertion: zero open positions |
| 15:30 | Session close; ledger lock and daily seal |

**7.3** Zero overnight positions. Zero unhedged expiry exposure.

**7.4** `POWER_OFF` is refused while any position has `status <> 'CLOSED'`.

**7.5** The local runtime binds only `127.0.0.1:6262`; any other port is refused
and a busy port is a hard exit.

---

## SCHEDULE A — RESOLVED OPERATING PARAMETERS

| Parameter | Resolution |
|---|---|
| Universe | NIFTY 50, BANKNIFTY, FINNIFTY |
| Instrument type | European-style cash-settled index options |
| Data access | Read-only Kite endpoints; no order APIs |
| Session | 09:15–15:30 IST, intraday only |
| Daily hunting target | 50 paper trades, risk-veto subordinate |
| Strategy count | Exactly 20 |
| Regime count | Exactly 6 |
| Learning buckets | Exactly 120 |
| Lookback | 7 calendar days; ≤ 375 five-minute bars |
| Warm-up | 160 bars; 20 ATR-percentile samples |
| Entry freeze | 14:45 IST |
| Terminal square-off | 15:15 IST |
| Ledger seal | 15:30 IST |
| Currency | Integer paise |
| Persistence | SQLite WAL, `synchronous = FULL` |

---

## SCHEDULE B — EXPERIENCE SCORE

Each of the 120 buckets keeps `wins_counter` and `losses_counter` in `[0, 9]`,
plus an unbounded integer `experience_score`.

- A winning closed trade increments the win counter modulo 10.
- A losing closed trade increments the loss counter modulo 10.
- A wrap from 9 to 0 adds `+10` for wins or `-5` for losses.
- An exact-zero scratch changes neither counter nor score.
- The opposite counter is never touched by a wrap.
- Scores may go negative; no strategy is retired.
- Each closed trade writes one immutable `score_events` row with a unique
  `trade_id`.

---

## SCHEDULE C — COST AND FRICTION

Brokerage, statutory charges, exchange fees, stamp duty, GST and slippage are
mandatory. Exact formulas and versioned rates are in `ARCHITECTURE.md`. Slippage
is applied once inside the fill price, never again as a charge line.

---

## SCHEDULE D — ENFORCEMENT

| Law | Enforcement |
|---|---|
| 1 — paper isolation | Capability-token scan; code review; no order modules |
| 2 — no overfitting | Capability-token scan; architecture review |
| 3 — seven-day memory | Future ingestion guard, SQL check, memory bound, doctrine tests |
| 4 — fixed matrix | 20 strategy rows, 6 regime IDs, 120 seeded buckets; registry count test |
| 5 — integer accounting | Schema verifier; no `REAL`; decimal rounding tests |
| 6 — sentinel hegemony | Out-of-band sentinel; append-only risk events; fail-closed gate |
| 7 — intraday lifecycle | Session scheduler, 14:45 freeze, 15:15 square-off, 15:20 assertion |

Active Phase 1 gates: protected hashes, mirror parity, paper-isolation scan,
schema sync, identity scrub, zero-background scan, port pin and secret scan.

---

## SCHEDULE E — RESIDUAL PENDING ITEMS

The following are not laws and remain open in `OPEN_QUESTIONS.md`:

- FINNIFTY strike width, lot size and tick conventions;
- exact definitions for discretionary trigger terms;
- dynamic slippage under severe liquidity contraction;
- crash reconciliation after `SIGKILL` mid-trade;
- fragmented tick-packet handling;
- `TAKE_BREAK` disposition modal implementation details.

No unresolved item may be silently defaulted in code.

---

## AMENDMENT

This Constitution changes only by explicit owner amendment, with a recorded
rationale, updated mirrors, `make pin`, and passing `make verify` and
`make test`. Until ratification it remains `1.0.0-DRAFT`.
