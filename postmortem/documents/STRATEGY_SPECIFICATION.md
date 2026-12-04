# SANDWICH — STRATEGY SPECIFICATION

**Document ID:** `DOC-SW-STRAT-001`  
**Version:** `1.1.0-LOCKED`  
**Status:** `PERMANENT — CRYPTO OPTIONS FREEZE`  
**Authority:** Article IV of `SANDWICH_CONSTITUTION.md`.

Sandwich trades a frozen register of exactly **20** independent cryptocurrency
option structures. This document is the authoritative description of that
register. The executable registry is `app/domain/strategies.py`; it must match
this document exactly.

---

## 1. UNIVERSE AND SIZING

- Underlyings: **BTC** and **ETH** options listed on Delta Exchange India.
- Settlement currency: **USDT**.
- Perpetual futures may be used only as reference pricing or a synthetic delta
  hedge; they are never a standalone directional strategy.
- Each parent trade is **one baseline structure**. The structural leg ratios
  declared below (for example a 1×2 backspread) are part of that structure and
  are not size scaling. No score, LCB, win rate, vega or quota may change size.
- The maximum loss bound is `L_max = R_contract`; every structure must satisfy
  `0 < R_plan ≤ R_contract < ∞`.
- No naked or unbounded short option is permitted. Every short leg is covered by
  a long leg of the same option type.

---

## 2. THE TWENTY STRATEGIES

`off` is the strike offset in units of the nearest-expiry strike spacing around
the ATM strike. `×n` is the fixed structural ratio. `SAME`, `NEAR` and `FAR`
select the expiry. Holding caps are in minutes.

| ID | Name | Family | Eligible regimes | Structure | `L_max` kind | Hold |
|---|---|---|---|---|---|---|
| STRAT-01 | Bull Momentum Long Call | MOMENTUM | REG-01, REG-05 | LONG CALL off=0 ×1 SAME | LONG_PREMIUM | 240 |
| STRAT-02 | Bear Momentum Long Put | MOMENTUM | REG-02, REG-05 | LONG PUT off=0 ×1 SAME | LONG_PREMIUM | 240 |
| STRAT-03 | Bull Call Debit Spread | DIRECTIONAL_SPREAD | REG-01, REG-05 | LONG CALL off=0 ×1; SHORT CALL off=1 ×1 | DEBIT | 480 |
| STRAT-04 | Bear Put Debit Spread | DIRECTIONAL_SPREAD | REG-02, REG-05 | LONG PUT off=0 ×1; SHORT PUT off=-1 ×1 | DEBIT | 480 |
| STRAT-05 | Bull Put Credit Spread | DIRECTIONAL_SPREAD | REG-01, REG-03 | SHORT PUT off=-1 ×1; LONG PUT off=-2 ×1 | CREDIT_WIDTH | 480 |
| STRAT-06 | Bear Call Credit Spread | DIRECTIONAL_SPREAD | REG-02, REG-03 | SHORT CALL off=1 ×1; LONG CALL off=2 ×1 | CREDIT_WIDTH | 480 |
| STRAT-07 | Market Neutral Iron Condor | RANGE_THETA | REG-03, REG-06 | SHORT PUT off=-1; LONG PUT off=-3; SHORT CALL off=1; LONG CALL off=3 (all ×1) | CREDIT_CONDOR | 720 |
| STRAT-08 | Pinned ATM Iron Butterfly | RANGE_THETA | REG-03, REG-06 | SHORT CALL off=0; SHORT PUT off=0; LONG CALL off=1; LONG PUT off=-1 (all ×1) | CREDIT_WIDTH | 720 |
| STRAT-09 | Long Straddle Volatility Breakout | VOL_EVENT | REG-05 | LONG CALL off=0 ×1; LONG PUT off=0 ×1 | LONG_PREMIUM | 240 |
| STRAT-10 | Long Strangle Volatility Breakout | VOL_EVENT | REG-05 | LONG CALL off=1 ×1; LONG PUT off=-1 ×1 | LONG_PREMIUM | 240 |
| STRAT-11 | Broken-Wing Butterfly (Skewed Call Fly) | RANGE_THETA | REG-03, REG-06 | LONG CALL off=0 ×1; SHORT CALL off=1 ×2; LONG CALL off=3 ×1 | CREDIT_WIDTH | 720 |
| STRAT-12 | Epoch VWAP Pullback Long Call | MOMENTUM | REG-01 | LONG CALL off=1 ×1 | LONG_PREMIUM | 240 |
| STRAT-13 | Epoch VWAP Rejection Long Put | MOMENTUM | REG-02 | LONG PUT off=0 ×1 | LONG_PREMIUM | 240 |
| STRAT-14 | Diagonal / Calendar Spread | CALENDAR | REG-03 | SHORT CALL off=0 ×1 NEAR; LONG CALL off=0 ×1 FAR | DEBIT | 4320 |
| STRAT-15 | Expiry-Day 0DTE Gamma Scalp | SCALP | REG-01, REG-02, REG-05 | variant CALL: LONG CALL off=0 ×1; variant PUT: LONG PUT off=0 ×1 | LONG_PREMIUM | 30 |
| STRAT-16 | Bollinger Squeeze Breakout Debit Spread | DIRECTIONAL_SPREAD | REG-05 | variant CALL: LONG CALL off=1 ×1, SHORT CALL off=3 ×1; variant PUT: LONG PUT off=-1, SHORT PUT off=-3 | DEBIT | 480 |
| STRAT-17 | Ratio Put Backspread | DIRECTIONAL_SPREAD | REG-02, REG-05 | SHORT PUT off=0 ×1; LONG PUT off=-3 ×2 | CREDIT_RATIO | 480 |
| STRAT-18 | Ratio Call Backspread | DIRECTIONAL_SPREAD | REG-01, REG-05 | SHORT CALL off=0 ×1; LONG CALL off=3 ×2 | CREDIT_RATIO | 480 |
| STRAT-19 | Extreme Band Reversion Butterfly | RANGE_THETA | REG-04 | variant CALL: LONG CALL off=-1, SHORT CALL off=0 ×2, LONG CALL off=1; variant PUT mirrors | DEBIT | 720 |
| STRAT-20 | Epoch-Open Multi-Tranche Scalp | SCALP | REG-01, REG-02 | variant CALL: LONG CALL off=0 ×1; variant PUT: LONG PUT off=0 ×1 | LONG_PREMIUM | 30 |

### 2.1 Directional variants

STRAT-15, STRAT-16, STRAT-19 and STRAT-20 have frozen `CALL` and `PUT`
variants. The execution configuration must supply an explicit direction for
these strategies. If no direction is configured, the resolver **skips** the
strategy; it never guesses a direction.

### 2.2 Maximum-loss kinds

| Kind | `L_max` |
|---|---|
| `LONG_PREMIUM` | premium + friction |
| `DEBIT` | net debit + friction |
| `CREDIT_WIDTH` | width − net credit + friction |
| `CREDIT_CONDOR` | 2 × width − net credit + friction |
| `CREDIT_RATIO` | 3 × width − net credit + friction |

`R_plan` is the planned stop plus friction and must not exceed `R_contract`.
A candidate that violates the bound is rejected before execution.

### 2.3 Technical entry triggers

Every frozen structure has a declarative trigger set in
`app/domain/triggers.py`. The trigger is evaluated on one synchronized
`MarketView` built from closed five-minute bars (`app/domain/signals.py`). A
candidate is constructed only when **both** the trigger set is true and the
structural contract in §2 is valid; the Layer 4 Sentinel then has the only veto.

| ID | Trigger set (crypto-adapted) |
|---|---|
| STRAT-01 | close > EMA9 > EMA20; Supertrend up; RSI 60–75; volume > 1.5× SMA20 |
| STRAT-02 | close < EMA9 < EMA20; Supertrend down; RSI 25–40; volume > 1.5× SMA20 |
| STRAT-03 | close > EMA20 > EMA50; ADX > 20; MACD histogram > 0 |
| STRAT-04 | close < EMA20 < EMA50; ADX > 20; MACD histogram < 0 |
| STRAT-05 | close ≤ lower Bollinger × 1.001; RSI ≥ 45 |
| STRAT-06 | close ≥ upper Bollinger × 0.999; RSI ≤ 55 |
| STRAT-07 | ADX < 18; BBW rank < 20; ATR percentile < 25; day range < 1% |
| STRAT-08 | ADX < 15; ATR percentile < 10 |
| STRAT-09 | BBW rank < 10; close outside Bollinger; volume > 2× SMA20 |
| STRAT-10 | RV percentile > 85; 3-day high/low break; ATR rising; Keltner inside Bollinger |
| STRAT-11 | BBW rank < 20; 15 ≤ ADX < 25; EMA20 > EMA50 |
| STRAT-12 | close ≥ VWAP; within 0.2% of VWAP; RSI ≥ 45; close > EMA20 |
| STRAT-13 | close ≤ VWAP; within 0.2% of VWAP; RSI ≤ 55; close < EMA20 |
| STRAT-14 | ADX < 20; ATR flat (≤15% change vs 5 bars ago) |
| STRAT-15 | nearest expiry ≤ 24h; volume > 2.5× SMA20; swing high/low break |
| STRAT-16 | BBW rank < 15; Bollinger inside Keltner; close outside Bollinger |
| STRAT-17 | RV percentile > 80; close < EMA50; volume > 1.5× SMA20; 3-day low break |
| STRAT-18 | close > EMA50; volume > 2× SMA20; 3-day high break |
| STRAT-19 | band wick with RSI < 25 (oversold) or RSI > 75 (overbought) |
| STRAT-20 | 00:00–00:30 UTC epoch window; volume > 3× SMA20; Supertrend defined |

Crypto adaptations: the synthetic day is **00:00 UTC**; there is no IST session
or cash square-off; “0DTE” means the nearest expiry is within 24 hours. For
STRAT-15/16/19/20 the CALL/PUT direction is derived from the frozen trigger when
no explicit direction is configured; the structural contract remains Sandwich’s
own.

---

## 3. REGIME ELIGIBILITY IS STRUCTURAL

For a classified regime `R_j`, the eligible set is exactly:

```text
Eligible(R_j) = { S_i | R_j ∈ eligible_regimes(S_i) }
```

No experience score, win rate, R-multiple, LCB, sample size, variance or
standard deviation may add, remove, reorder or suppress a strategy. Every
strategy operates independently; buckets never share scores or counters.

---

## 4. HOLDING HORIZONS

| Family | Strategies | Maximum hold |
|---|---|---|
| Scalp | STRAT-15, STRAT-20 | 30 minutes |
| Momentum | STRAT-01, STRAT-02, STRAT-12, STRAT-13 | 4 hours |
| Directional spread | STRAT-03, STRAT-04, STRAT-05, STRAT-06, STRAT-16, STRAT-17, STRAT-18 | 8 hours |
| Range / theta | STRAT-07, STRAT-08, STRAT-11, STRAT-19 | 12 hours |
| Volatility event | STRAT-09, STRAT-10 | 4 hours |
| Calendar | STRAT-14 | 72 hours or near-expiry settlement |

Every non-calendar position exits by `min(family cap, contract expiry − 15
minutes)`. An expired option may never remain `OPEN`.

---

## 5. INDEPENDENCE AND NO ELIMINATION

- Exactly 20 strategies and exactly 6 regimes produce exactly 120 isolated
  `(strategy, regime)` buckets.
- A bucket's counters, score and diagnostics are never pooled, normalised or
  averaged with another bucket.
- A negative score is legal and never culls, disables or retires a strategy.
- No strategy may be added, removed or replaced at runtime without an owner
  amendment.

---

## AMENDMENT 2.0.0 — EXECUTABLE PROFILES FOR ALL TWENTY STRATEGIES

Each strategy now declares three things the engine consumes:

1. **execution classes** — the preference order. `OPTION` is always first;
   `PERP` and `SPOT` are fallbacks only where the documented thesis is a
   directional long premium. Credit, condor, butterfly and calendar theses
   remain option-only because a linear instrument cannot reproduce their payoff.
2. **exit policy** — stop and target as exact fractions of `R_contract`, with an
   optional trailing arm/distance. These are executable, not prose.
3. **assessment entry** — the observation set that, together with a compatible
   assessment state and a minimum confidence, can supply a documented
   alternative entry. A trigger-only strategy has an empty set.

| ID | Classes | Stop | Target | Trail | Assessment entry |
|---|---|---|---|---|---|
| STRAT-01 | OPTION, PERP, SPOT | 0.20 | 0.35 | arm 0.20 / 0.10 | BULLISH/HIGH_VOLATILITY 60, ema_stack + mtf |
| STRAT-02 | OPTION, PERP, SPOT | 0.20 | 0.40 | arm 0.25 / 0.12 | BEARISH 60, ema_stack + mtf |
| STRAT-03 | OPTION | 0.40 | 0.50 | — | BULLISH/HIGH_VOLATILITY 55, ema_short + macd |
| STRAT-04 | OPTION | 0.40 | 0.50 | — | BEARISH 55, ema_short + macd |
| STRAT-05 | OPTION | 0.833 | 0.233 | — | range/neutral filter |
| STRAT-06 | OPTION | 0.833 | 0.233 | — | range/neutral filter |
| STRAT-07 | OPTION | 0.176 | 0.106 | — | RANGE filter |
| STRAT-08 | OPTION | 0.60 | 0.60 | — | RANGE filter |
| STRAT-09 | OPTION | 0.18 | 0.30 | — | HIGH_VOLATILITY filter |
| STRAT-10 | OPTION | 0.25 | 0.40 | — | HIGH_VOLATILITY filter |
| STRAT-11 | OPTION | 1.00 | 0.50 | — | RANGE filter |
| STRAT-12 | OPTION, PERP, SPOT | 0.20 | 0.35 | arm 0.20 / 0.10 | BULLISH/HIGH_VOLATILITY 50, vwap + ema_short |
| STRAT-13 | OPTION, PERP, SPOT | 0.20 | 0.35 | arm 0.20 / 0.10 | BEARISH 50, vwap + ema_short |
| STRAT-14 | OPTION | 0.20 | 0.25 | — | RANGE filter |
| STRAT-15 | OPTION, PERP | 0.25 | 0.50 | — | directional/high-vol 55, breakout |
| STRAT-16 | OPTION | 0.35 | 0.45 | — | HIGH_VOLATILITY filter |
| STRAT-17 | OPTION | 0.50 | 0.60 | — | BEARISH 55, breakdown + volume |
| STRAT-18 | OPTION | 0.50 | 0.60 | — | BULLISH/HIGH_VOLATILITY 55, breakout + volume |
| STRAT-19 | OPTION | 0.30 | 0.35 | — | range/high-vol filter |
| STRAT-20 | OPTION, PERP | 0.12 | 0.15 | — | directional/high-vol 50, volume |

### Entry correctness

- **STRAT-05/06** previously required a lower-band close *and* RSI ≥ 45
  (bull put) or an upper-band close *and* RSI ≤ 55 (bear call). Those
  conditions contradict the band event itself. They now require the band touch
  plus a non-collapsing RSI band (30–55 / 45–70) with a two-point tolerance
  against the prior RSI. The documented bounce/back-test is honoured without
  demanding an impossible simultaneous reading.
- **STRAT-08** does not implement max-OI strike detection; it selects ATM and
  documents the approximation. **STRAT-14** does not enforce DTE windows beyond
  the venue's listed near/far expiries; the resolver uses the two nearest live
  expiries and the settlement buffer.
- **STRAT-15** remains a genuine 0DTE rule (nearest expiry ≤ 24h). It is not
  relaxed to manufacture frequency.
- Every strategy is validated by `tests/unit/test_every_strategy.py`, which
  builds a real candidate for all 20 against a deterministic captured-shape
  chain. Appearing in the registry is not the test.

### Duplicate prevention

`signal_key = strategy:underlying:closed_bar:direction` is unique in
`signal_events`. The parent `trade_id` is
`STRAT-xx-UNDERLYING-barhash-digest`. Re-evaluating the same bar cannot open a
second entry; the next bar is a new legitimate event and gets a new trade id.
Two different strategies on the same bar are distinct signal keys.

### Instrument compatibility

Options require a live chain and the full Liquidity Gate. Perpetuals require
turnover ≥ 5M USDT, OI ≥ 1M USDT, a two-sided spread ≤ 5 bps, a present
top-of-book size and |funding| ≤ 0.05% per cycle. Spot requires a two-sided
quote, a spread ≤ 5 bps, turnover ≥ 5M USDT and a present top-of-book size; it
has no OI or expiry. A missing measurement fails closed.
