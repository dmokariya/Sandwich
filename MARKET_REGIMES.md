# SANDWICH — MARKET REGIMES

**Document ID:** `DOC-SW-REG-001`  
**Version:** `1.2.0-LOCKED`
**Status:** `PERMANENT — MULTI-UNDERLYING REGIME ISOLATION`
**Authority:** Article V and the G0–G7 waterfall.

This document freezes the six canonical crypto regimes and the deterministic
classification waterfall. The Phase 3.1 implementation is
`app/domain/regimes.py`; it must match this document exactly.

---

## 1. REGIME TAXONOMY

| ID | Machine name | Definition |
|---|---|---|
| `REG-01` | `STRONG_BULL_TREND` | ADX ≥ 25, +DI − −DI ≥ 7, close > EMA20, EMA slope > 0 |
| `REG-02` | `STRONG_BEAR_TREND` | ADX ≥ 25, −DI − +DI ≥ 7, close < EMA20, EMA slope < 0 |
| `REG-03` | `LOW_VOL_RANGEBOUND` | ADX < 20, ATR percentile < 35, flat moving averages |
| `REG-04` | `HIGH_VOL_RANGEBOUND` | ADX < 20, ATR percentile > 65, wide choppy swings |
| `REG-05` | `VOLATILITY_EXPANSION_BREAKOUT` | BBW crosses above p80, volume > 1.5× SMA20, ATR > 1.5× 7-day average |
| `REG-06` | `VOLATILITY_CONTRACTION_SQUEEZE` | Bands inside Keltner, BBW < p20, contracting ATR |

Exactly one regime may be emitted per closed bar. The taxonomy is a waterfall:
the first true rule wins. A regime is never inferred from missing data.

---

## 2. DATA CONTRACT

| Construct | Definition |
|---|---|
| Bar | 5 minutes |
| Trading calendar | 24/7/365 |
| Maximum window | 7 calendar days = 168 hours = **2,016 bars** |
| Warm-up | **160 consecutive bars** |
| Minimum ATR-percentile population | 20 samples |
| Feed latency gate | ≤ 5.0 seconds |
| Forming bars | Prohibited |
| Idempotency | Unique `(instrument_symbol, candle_open_at)` |
| Regime scope | One independent `MarketView` per Annex A underlying |
| Cross-underlying pooling | Prohibited: no shared percentile, no shared warm-up |
| Entries | Blocked for an underlying whose own view is `INSUFFICIENT_DATA` |

A full day is 288 five-minute bars. A week is 2,016 bars. Any older row is
rejected at ingest and purged by the epoch retention job.

Each Annex A underlying carries its own five-minute ring, its own 2,016-bar
window and its own 160-bar warm-up. Percentiles, ATR populations and indicator
state are computed per underlying and are never pooled. A missing or short ring
blocks new entries for that underlying only; it does not block another
underlying and it never blocks an exit. At ratification only BTC and ETH carry
an option chain, so only their views can produce option candidates.

---

## 3. INDICATOR PARAMETERS

| Construct | Definition |
|---|---|
| EMA/SMA short | 20 bars |
| EMA/SMA long | 50 bars |
| ADX / +DI / −DI | 14 bars, Wilder |
| ATR | 14 bars, Wilder |
| RSI | 14 bars, Wilder |
| Bollinger Bands | 20 bars, 2.0σ |
| Bollinger Band Width | `(UB − LB) / SMA20 × 100` |
| Keltner Channels | EMA20 ± 1.5 × ATR20 |
| MACD | 12 / 26 / 9 |
| BBW percentile | most recent 150 bars |
| ATR percentile | 7-day five-minute population, 0–100, ties lower |
| Epoch VWAP | anchored at 00:00 UTC |
| Slope(EMA20) | `(EMA20[t] − EMA20[t−3]) / 3` |
| `ATR_surge` | `ATR14[t] > 1.5 × mean(ATR14 over 7d)` |
| `Vol_expansion` | `Volume[t] > 1.5 × SMA20(Volume)` |
| `ATR_contracting` | `ATR14[t] < ATR14[t−5]` |
| `Flat_MA` | `|EMA20[t] − EMA20[t−3]| / Close < 0.001` |

Percentile thresholds are computed on each underlying's own seven-day
distribution. No cross-underlying pooling and no external volatility index is
used.

---

## 4. G0–G7 WATERFALL

### G0 — Adequacy gate (always first)

```text
feed latency ≤ 5.0s
AND all required indicators are finite
AND bars_5m ≥ 160
AND ATR percentile population ≥ 20
```

If any condition fails:

```text
status = INSUFFICIENT_DATA
regime_id = NULL
reason = ADEQUACY_GATE
```

No trading label is emitted. New entries are blocked.

Every non-classified evaluation also carries a machine-readable diagnostic so an
operator is told the missing input and the remedy instead of a bare state:

| Code | Meaning | Example action |
|---|---|---|
| `NO_BARS` | no closed bar in the ring | start the feed; wait up to 5 minutes |
| `WARMUP` | fewer than 160 closed bars | detail reports `n/160` and the estimated wait |
| `FEED_STALLED` | latency above 5.0 s or unknown | wait for reconnect; check the network |
| `DUPLICATE_BARS` | replayed candle open time | reconnect if it persists |
| `INVALID_BARS` | non-finite or OHLC-inconsistent bars | hydration retries on the next sweep |
| `INDICATORS_UNAVAILABLE` | named indicators are undefined | wait for more closed bars |
| `NO_MATCH` | G1–G6 did not match | names the nearest failing condition (ADX dead zone, 35–65 ATR band, flat averages, direction) |
| `CLASSIFIED` | a rule matched | — |

The diagnostic is observational. It never changes the regime, the gate, strategy
eligibility, sizing or dispatch; it only explains the fail-closed state.

### G1 — `REG-06` VOLATILITY_CONTRACTION_SQUEEZE

```text
UB < KC_upper
AND LB > KC_lower
AND BBW < BBW_p20
AND ATR_contracting
```

### G2 — `REG-05` VOLATILITY_EXPANSION_BREAKOUT

```text
BBW[t] ≥ BBW_p80
AND BBW[t−1] < BBW_p80
AND Vol_expansion
AND ATR_surge
```

The BBW condition is a crossing, not a level.

### G3 — `REG-01` STRONG_BULL_TREND

```text
ADX ≥ 25
AND (+DI − −DI) ≥ 7
AND Close > EMA20
AND Slope(EMA20) > 0
```

### G4 — `REG-02` STRONG_BEAR_TREND

```text
ADX ≥ 25
AND (−DI − +DI) ≥ 7
AND Close < EMA20
AND Slope(EMA20) < 0
```

### G5 — `REG-03` LOW_VOL_RANGEBOUND

```text
ADX < 20
AND ATR_pct < 35
AND Flat_MA
```

### G6 — `REG-04` HIGH_VOL_RANGEBOUND

```text
ADX < 20
AND ATR_pct > 65
```

### G7 — No match

```text
status = INSUFFICIENT_DATA
regime_id = NULL
reason = NO_REGIME_MATCH
```

`ADX < 20` with `35 ≤ ATR_pct ≤ 65` is deliberately unclassified. This is a
fail-closed transition zone, not a coverage bug. Position management continues;
new entries are blocked.

---

## 5. NORMATIVE FORMULAS

```text
REG-06: UB < KC_upper ∧ LB > KC_lower ∧ BBW < BBW_p20
        ∧ ATR14[t] < ATR14[t−5]

REG-05: BBW[t] ≥ BBW_p80 ∧ BBW[t−1] < BBW_p80
        ∧ Vol > 1.5 × SMA20(Vol)
        ∧ ATR14 > 1.5 × mean(ATR14 over 7d)

REG-01: ADX ≥ 25 ∧ (+DI − −DI) ≥ 7
        ∧ Close > EMA20 ∧ Slope(EMA20) > 0

REG-02: ADX ≥ 25 ∧ (−DI − +DI) ≥ 7
        ∧ Close < EMA20 ∧ Slope(EMA20) < 0

REG-03: ADX < 20 ∧ ATR_pct < 35
        ∧ |EMA20[t] − EMA20[t−3]| / Close < 0.001

REG-04: ADX < 20 ∧ ATR_pct > 65
```

---

## 6. FAIL-CLOSED BEHAVIOUR

If any of the following occurs:

- fewer than 160 bars;
- fewer than 20 ATR-percentile samples;
- NaN or infinity in any indicator;
- feed latency > 5 seconds;
- incomplete or missing bar;
- duplicate/out-of-order packet that cannot be resolved;
- no waterfall rule matches;

then:

1. emit `INSUFFICIENT_DATA`;
2. set `regime_id = NULL`;
3. block new entries;
4. preserve existing position exits and risk management;
5. write an audit record with the failure reason and its diagnostic
   (`code`, `missing`, `detail`, `action`) inside `indicators_json`.

No synthetic bar, interpolation or inferred regime is permitted.

---

## 7. AUDITABILITY

Every evaluation writes:

```text
instrument_symbol, candle_open_at, status, regime_id,
matched_rule (G0…G7), bars_5m, feed_latency_ms,
indicators_json, previous_regime_id, transition_flag, evaluated_at
```

The unique key is `(instrument_symbol, candle_open_at)`. Here
`instrument_symbol` is the underlying's five-minute ring symbol (`BTCUSD`,
`ETHUSD`, …), never an option contract, so one regime is never duplicated across
the strikes of a chain. Replaying the same closed bar is idempotent and cannot
double-score a trade.

---

## AMENDMENT 2.0.0 — CONTINUITY LADDER FOR G7

The frozen G1–G6 waterfall is unchanged. A bar that matches no rule previously
became `INSUFFICIENT_DATA` and blocked every entry until the tape re-entered a
frozen gate. In live crypto that produces long no-trade stretches in the
20–25 ADX transition band, without any risk benefit.

The live evaluator (`evaluate_regime(..., continuity=True)`) therefore applies a
deterministic ladder **only when G1–G6 do not match**:

```text
ADX >= 20 and +DI > -DI and close >= EMA20   -> REG-01
ADX >= 20 and -DI > +DI and close <= EMA20   -> REG-02
ADX >= 20 otherwise                          -> the stronger DI side
ADX < 20 and ATR percentile > 65             -> REG-04
ADX < 20 otherwise                           -> REG-03
```

The evaluation is marked `gate_matched = G7` and the diagnostic code is
`CONTINUITY`, so the UI and audit trail never claim a frozen gate fired. The
strategy trigger and the directional assessment still decide whether a trade
exists; continuity is a classification, not a signal. `classify_features` keeps
returning `(None, "G7")` for direct callers and tests, preserving the frozen
waterfall contract.
