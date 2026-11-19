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
