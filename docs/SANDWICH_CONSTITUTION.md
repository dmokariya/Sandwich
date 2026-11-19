# SANDWICH — CONSTITUTION

**Document ID:** `DOC-SW-CONST-001`  
**Version:** `1.2.0-LOCKED`  
**Status:** `PERMANENT — CRYPTO OPTIONS FREEZE`  
**Phase:** `0.3.2-INIT — ECONOMIC R-MULTIPLE AMENDMENT`

This document is the supreme law of Sandwich. It is permanent and inviolable.
No developer, sub-agent, configuration flag or future module may override,
weaken or bypass it. A change requires an explicit owner amendment, updated
mirrors, a new hash pin and a recorded rationale.

---

## ARTICLE I — PAPER SIMULATION ISOLATION

**1.1** Sandwich is a simulated paper-trading engine only.

**1.2** Zero live order-routing paths, real wallet balances or live exchange
execution credentials may exist in the codebase.

**1.3** Only public, read-only Delta Exchange India market data may be bound:

```text
REST       https://api.india.delta.exchange
WebSocket  wss://socket.india.delta.exchange
```

**1.4** Private execution, order submission, modification, cancellation,
deposit, withdrawal or transfer APIs are prohibited. API keys or secrets with
trading or transfer privileges are prohibited.

**1.5** If a forbidden credential is detected, boot fails closed and the value is
never logged or archived.

---

## ARTICLE II — ABSOLUTE BAN ON BACKTESTING AND FORWARD OPTIMIZATION

**2.1** Historical backtesting, walk-forward testing, curve-fitting, synthetic
optimization and genetic or grid parameter searches are prohibited.

**2.2** A module containing those capabilities may not be merged even if
disabled, unregistered or behind a flag.

**2.3** Learning is exclusively live-forward paper experience. Closed trades
update the experience scorecard; they never refit historical signals.

**2.4** No historical archive or bulk candle store may exist beyond Article III.

---

## ARTICLE III — STRICT 1-WEEK (7-CALENDAR-DAY) HORIZON CAP

**3.1** The historical candle and chart evaluation window is hard-capped at
**7 calendar days = 168 hours**.

**3.2** At five-minute resolution the absolute ceiling is:

```text
7 days × 24 hours × 12 bars/hour = 2,016 bars
```

**3.3** The database and ingest pipeline are architecturally incapable of
storing, reading or querying candles older than 7 calendar days. Ingest rejects
out-of-window rows; a retention trigger and epoch purge remove expired bars.

**3.4** No forming bar may be read. Evaluation is idempotent per
`(instrument_symbol, candle_open_at)`.

**3.5** No runtime flag, strategy input or environment variable may extend the
horizon.

---

## ARTICLE IV — EXACTLY 20 DISTINCT STRATEGIES

**4.1** The registry contains exactly **20** strategies, no more and no fewer.

**4.2** Every strategy must produce a distinct mathematical payoff curve.

**4.3** Unbounded and naked short options are banned. Every structure must
satisfy:

```text
0 < R_plan ≤ R_contract < ∞
```

where `R_plan` is the planned technical stop plus friction, and `R_contract`
is the absolute worst-case contract loss `L_max`.

**4.4** No strategy may be added, removed, retired or replaced at runtime. A
negative score never culls a strategy.

**4.5** BTC and ETH options are the strategy universe. Perpetual futures may be
used only as reference pricing or synthetic delta hedge, never as a standalone
directional strategy.

---

## ARTICLE V — THE SIX CANONICAL REGIMES AND 120 BUCKETS

**5.1** Market state maps into exactly six mutually exclusive regimes:

`REG-01` through `REG-06`, as frozen in `MARKET_REGIMES.md`.

**5.2** Exactly 20 strategies × 6 regimes = **120 isolated `(S_i, R_j)` experience
buckets**. There is zero cross-contamination, pooling or normalisation.

**5.3** A hard warm-up of **160 five-minute bars** is required. Below 160 bars,
or when any required indicator is undefined/NaN, the classifier fails closed to
`INSUFFICIENT_DATA` with `regime_id = NULL`.

**5.4** Evaluation is once per closed five-minute bar. The first matching
waterfall rule wins.

---

## ARTICLE VI — PURE +10 / −5 EXPERIENCE SCORING ENGINE

**6.0** A closed parent trade is classified exclusively from its **post-cost
R-multiple**, computed with exact Decimal arithmetic:

```text
R_i = net_realized_PnL_atomic / R_plan_atomic
WIN      if R_i >= +0.35
SCRATCH  if -0.10 <= R_i < +0.35
LOSS     if R_i < -0.10
```

Net realized P&L includes exchange fees, GST, slippage applied in the fill,
funding and the TDS reserve. The economic R-band prevents fee noise and
micro-paisa/micro-cent drift from triggering a score event. A missing or
non-positive `R_plan` fails closed. R-multiples are the authoritative
classifier; the raw P&L sign is not.

**6.1** Each bucket maintains:

- `wins_counter` in `0…9`;
- `losses_counter` in `0…9`;
- `experience_score` in `(−∞, +∞)`;
- `total_promotions` and `total_demotions`.

**6.2** Ten wins: `wins_counter` reaches 10; score increases by `+10`;
`wins_counter` resets to 0; `losses_counter` is untouched.

**6.3** Ten losses: `losses_counter` reaches 10; score decreases by `−5`;
`losses_counter` resets to 0; `wins_counter` is untouched.

**6.4** SCRATCH band: `-0.10 <= R_i < +0.35`; neither counter increments and
the score is unchanged. Exact zero is a subset of this band. A micro-profit or
micro-loss inside the band is economically neutral.

**6.5** Negative scores, even −500, never cull, expire or eliminate a strategy.
The loop runs indefinitely.

**6.6** The update is one atomic SQL transaction on a terminal parent-trade exit,
with one idempotent `score_events` row per `trade_id`.

**6.7** Win rate, R-multiple, LCB, sample size, variance, standard deviation and
experience score are observational diagnostics. No statistical metric may
autonomously change position size, lot size, stop-loss rules, risk limits,
Sentinel limits, strategy eligibility, strategy survival or dispatch order. No
statistical metric may override a constitutional rule or a Layer 4 veto.

---

## ARTICLE VII — 50-TRADE DAILY HUNTING TARGET

**7.1** The operational search target is **up to 50 paper trades per synthetic
epoch** across all 20 strategies.

**7.2** This is a hunting ceiling, strictly subordinate to Layer 4 risk limits.

**7.3** No forced, low-conviction or synthetic trade is permitted. Sparse setups
are reported honestly; a risk veto always wins.

**7.4** The target never justifies bypassing a gate, fabricating a quote or
inflating a fill.

---

## ARTICLE VIII — AIR-GAPPED RISK SENTINEL (FAIL-CLOSED)

**8.1** Layer 4 operates out-of-band and holds absolute veto power.

**8.2** If any scoring, classification, diagnostic, feed or risk calculation
fails, returns NaN or is indeterminate, Layer 4 defaults to `FAIL-CLOSED`.

**8.3** Missing data is a veto. Absence of a veto is never approval.

**8.4** Every verdict is append-only and recorded before dependent execution.

**8.5** The seven gates and their thresholds are frozen in
`RISK_MANAGEMENT.md`.

---

## ARTICLE IX — 24/7 HORIZONS AND HOLDING HOROLOGY

**9.1** Crypto trades 24/7/365. There is no arbitrary 15:15 IST cash square-off.

**9.2** Trades are governed by dynamic **08:00 UTC (13:30 IST)** Delta Exchange
settlement expiries and the mandatory maximum holding horizon below.

**9.3** Maximum holding horizon by strategy family:

| Family | Strategies | Maximum hold |
|---|---|---|
| Scalp | STRAT-15, STRAT-20 | 30 minutes |
| Momentum | STRAT-01, STRAT-02, STRAT-12, STRAT-13 | 4 hours |
| Directional spread | STRAT-03, STRAT-04, STRAT-05, STRAT-06, STRAT-16, STRAT-17, STRAT-18 | 8 hours |
| Range / theta | STRAT-07, STRAT-08, STRAT-11, STRAT-19 | 12 hours |
| Volatility event | STRAT-09, STRAT-10 | 4 hours |
| Calendar | STRAT-14 | 72 hours or near-expiry settlement, whichever comes first |

**9.4** All non-calendar families must exit by:

```text
min(family cap, contract expiry − 15 minutes)
```

The 15-minute settlement buffer prevents a zombie position crossing expiry.

**9.5** Expiring options must settle or close; an expired contract may never
remain `OPEN`. Multi-day holds are permitted only inside the family cap and
before the settlement buffer.

**9.6** `POWER_OFF` is refused while any position has `status <> 'CLOSED'`.

---

## ARTICLE X — POWERGATE INVARIANT AND ZERO-CPU IDLE

**10.1** The only states are:

`POWER_OFF`, `POWER_ON`, `AUTOTRADER_RUNNING`, `TAKE_BREAK`.

**10.2** `POWER_OFF` is refused while any active position has
`status <> 'CLOSED'`, enforced in application logic and in
`trg_power_off_guard`.

**10.3** In `POWER_OFF`:

- background workers terminate;
- no timers, pollers, schedulers or reconnect loops run;
- no exchange socket remains open;
- application CPU is strictly `0.0%` while idle.

**10.4** The local runtime binds only `127.0.0.1:6262`. Any other port is refused;
a busy port is a hard exit.

---

## SCHEDULE A — BINDING SUBSIDIARY DOCUMENTS

| Document | Authority |
|---|---|
| `LEARNING_ENGINE.md` | Layers 1–3 formulas, R-multiples, Welford/LCB |
| `RISK_MANAGEMENT.md` | Layer 4 gates, max holding horizons, fees |
| `MARKET_REGIMES.md` | Six regimes and G0–G7 waterfall |
| `DATABASE_SCHEMA.md` | Canonical DDL and frozen ledger contracts |
| `DECISIONS.md` | ADR-001 to ADR-010 |

When a subsidiary document conflicts with this Constitution, this Constitution
wins and the subsidiary document must be amended.

---

## SCHEDULE B — ENFORCEMENT

| Article | Primary enforcement |
|---|---|
| I | Private-endpoint and credential token scan; code review |
| II | Capability-token scan; architecture review |
| III | SQL horizon guard, ingest rejection, retention purge |
| IV | Registry count `== 20`; payoff distinctness review; `L_max` bound |
| V | Six regime IDs; 120 seeded buckets; 160-bar gate |
| VI | Atomic bucket update; unique `score_events.trade_id` |
| VII | Target counter; risk veto precedence |
| VIII | Fail-closed sentinel; append-only `risk_events` |
| IX | Family horizon table; settlement buffer; expiry guard |
| X | Power guard, zero-socket check, port pin |

---

## AMENDMENT

Only an explicit owner amendment may change this document. It must include a
recorded rationale, mirrored byte-identical `docs/` copies, `make pin`, and
passing `make verify` and `make test`.

**Amendment 1.2.0 (2026-11-19).** Article VI §6.0/§6.4 restore the post-cost
R-multiple economic classifier: WIN at `R_i >= +0.35`, SCRATCH in
`[-0.10, +0.35)`, LOSS below `-0.10`, using exact Decimal arithmetic. This
supersedes the raw P&L sign rule of amendment 1.1.0. The owner determined that
sign-only classification lets fee noise and micro-paisa/micro-cent drift trigger
score increments. The +10/−5 arithmetic, 120-bucket isolation, observational
statistics and no-retirement rule are unchanged. `1.2.0-LOCKED` is absolute
until the next owner amendment.
