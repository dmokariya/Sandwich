# SANDWICH — EXECUTION SPECIFICATION

**Document ID:** `DOC-SW-EXEC-001`  
**Version:** `1.1.0-LOCKED`  
**Status:** `PERMANENT — CRYPTO OPTIONS FREEZE`  
**Authority:** Articles I, VII, VIII, IX and X of `SANDWICH_CONSTITUTION.md`.

This document describes the only execution path in Sandwich: deterministic,
depth-aware **paper** matching against public Delta Exchange India market data.
There is no live order route, no private endpoint and no credential with trading
privilege.

---

## 1. PIPELINE ORDER

```text
closed 5-minute bar
  → regime classifier (G0–G7)
  → structural eligible set (registry order)
  → one synchronized MarketView (Decimal indicators)
  → technical trigger match (frozen set per strategy)
  → structural proposal resolver (public instruments, L2 books, tickers)
  → Layer 4 Sentinel (seven gates)
  → depth-aware paper matcher
  → atomic order/position/trade_risk write
  → (at close) R-multiple + bucket update + score event
```

Any missing, stale, non-finite or indeterminate input stops the path. A failure
is a skip or a Sentinel veto, never a fabricated quote or a forced trade.

---

## 2. ELIGIBILITY AND ORDERING

- Eligibility is `{S_i | R_j ∈ eligible_regimes(S_i)}` for the classified
  regime. Registry order, then underlying, is the deterministic dispatch order.
- Each underlying has its own candle ring and its own synchronized `MarketView`.
  BTC candidates evaluate against BTCUSD; ETH candidates evaluate against
  ETHUSD.
- Experience score, win rate, R-multiple, LCB, sample size, variance and standard
  deviation are **not** inputs to eligibility or ordering.
- `MAX_PROPOSALS_PER_CYCLE = 200` and the daily ceiling of 50 are the only
  quantitative dispatch bounds. The 50 is a ceiling, never a quota.
- A missing variant direction skips a multi-variant strategy unless the frozen
  trigger supplies a deterministic CALL/PUT direction.
- Before structural resolution, the strategy must also match its frozen
  technical trigger set on the synchronized `MarketView`. A missing view,
  missing indicator or failed condition is a skip, never a fabricated entry.

---

## 3. PROPOSAL RESOLUTION

The resolver (`app/engine/pipeline.py`) reads only persisted public state:

- active `instruments` with a future expiry;
- public `v2/ticker` marks, indexes, Greeks and implied volatility;
- public L2 books from the WebSocket `l2_updates` channel.

The dead REST order-book route is not used by the execution path. When a
WebSocket book is absent or thinner than the requested quantity, the resolver
uses a one-level fallback from the ticker's best bid/ask; the matcher then
applies the standard illiquidity step to any quantity beyond that level.

For each eligible strategy it selects the nearest (or far) expiry, the ATM
strike and the frozen strike offsets. Expiries inside the 15-minute settlement
buffer are excluded. Then:

1. requires a ticker and a valid uncrossed book for every leg;
2. applies the Liquidity Gate L-1…L-7 from `RISK_MANAGEMENT.md` §2B; a failing
   leg skips the parent and is never substituted;
3. applies the fixed structural leg ratio (`×1`, `×2`);
4. computes premium, net debit/credit and width in integer micro-USDT;
5. computes `L_max`, `R_contract` and `R_plan` and enforces
   `0 < R_plan ≤ R_contract`;
6. derives candidate delta and vega from ticker Greeks, or BSM using ticker IV;
7. fails closed (skips) if any required input is missing.

---

## 4. SENTINEL

The Sentinel is evaluated out of band and has absolute veto. Its seven gates and
thresholds are frozen in `RISK_MANAGEMENT.md`. `evaluate` returns a veto on any
exception, missing input or non-finite value. Every verdict is appended to
`risk_events` before any dependent write. No strategy may read, edit or bypass a
verdict.

---

## 5. PAPER MATCHER

`app/engine/matcher.py` fills each leg by walking the resting L2 side:

```text
slippage = max(
    ceil((ask − bid) / 2),
    abs(VWAP(Q) − top),
    ceil(0.0020 × LTP)
)
buy fill  = best ask + slippage
sell fill = max(1, best bid − slippage)
```

If resting depth is below `Q`, the remainder is priced at the worst observed
level plus one 20-bps illiquidity step. Entry fee is
`min(0.0003 × underlying notional, 0.10 × option premium)`; GST is `0.18 × fee`
and is attributed per leg. Entry friction is debited from the paper balance at
once. Orders and positions are written atomically; a duplicate
`parent_trade_id` rolls back, and an unseeded paper account is a hard error with
no write.

---

## 6. SETTLEMENT AND NET REALIZED P&L

At close, `settle_parent` computes, for each leg:

```text
leg_gross = signed(exit − entry) × quantity × contract_multiplier
leg_net   = leg_gross
          − entry_exchange_fee − entry_gst
          − exit_exchange_fee  − exit_gst
```

TDS is reserved at parent level at 1% of a positive gross settlement. Parent net
realized P&L is:

```text
net_realized = Σ leg_net − tds_reserve
```

`positions.pnl_micro_usdt` stores each leg's net before the parent-level TDS;
`score_events.net_pnl_micro_usdt` stores the authoritative parent net.

The paper balance is credited `gross − exit_friction − tds_reserve` because entry
friction was already debited. Exit fee uses the same taker schedule as entry and
the current public index mark when available, falling back to the entry mark
stored in position metadata.

### 6.1 Outcome and learning

Classification is the post-cost R-multiple: `R = net_realized / R_plan`, with
WIN at `R >= +0.35`, SCRATCH in `[-0.10, +0.35)`, LOSS below `-0.10`. A missing
or non-positive `R_plan` fails closed. Exact zero is a subset of the scratch
band.

The position close, the TDS reserve, the entry `(strategy, regime)` bucket
update and the single `score_events` row commit in one `BEGIN IMMEDIATE`
transaction. `score_events.trade_id` is unique, so replay cannot double-count.
A failure rolls back every part.

---

## 7. WARM-UP HYDRATION

On `POWER_ON`, the orchestrator requests the preceding **seven calendar days**
(168 hours) of BTC/ETH five-minute candles from the public REST adapter. The
ring is hard-capped at 2,016 bars and the classifier needs 160. Hydration fills
the ring to the cap when the public endpoint returns the full window and
reloads only five-minute-aligned rows.

- The request uses no API key, private header or authenticated endpoint.
- Boot seeds the 10,000 USDT paper account before any worker starts.
- A failed fetch writes a `WARNING` to `system_logs` and leaves the ring below
  160, so the classifier stays in `INSUFFICIENT_DATA` (`regime_id = NULL`).
- The existing 30-second sweeper retries hydration on its next tick while the
  ring is short.
- The live WebSocket feed buffers the forming bar and emits the previous bar
  only when the next bar starts, so trigger and regime evaluation never read a
  forming candle.

---

## 8. LIFECYCLE AND PERSISTENCE

- States are exactly `POWER_OFF`, `POWER_ON`, `AUTOTRADER_RUNNING`, `TAKE_BREAK`.
- `POWER_OFF` is refused while any position is not `CLOSED`, in application code
  and in `trg_power_off_guard`.
- `POWER_OFF` tears down registered workers and sockets; idle CPU is 0.0%.
- The process binds only `127.0.0.1:6262` and never falls back to another port.
- SQLite uses WAL and `synchronous=FULL`. Counters, positions, score events and
  risk verdicts survive restart.
- On boot, state is reconciled and the integrity manifest is verified before
  any execution path is reachable.

---

## 9. EXPLICIT NON-CAPABILITIES

Sandwich contains no live order submission, modification or cancellation; no
deposit, withdrawal or transfer route; no API key with trading privilege; no
backtesting, walk-forward or parameter optimisation; and no historical archive
beyond the seven-day candle horizon.
