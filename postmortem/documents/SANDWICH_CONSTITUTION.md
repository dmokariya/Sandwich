# SANDWICH — CONSTITUTION

**Document ID:** `DOC-SW-CONST-001`  
**Version:** `3.0.0-LOCKED`
**Status:** `PERMANENT — VENUE-INDEPENDENT MULTI-ASSET ENGINE`
**Phase:** `2.0.0-ACTIVE — UNIVERSAL OPPORTUNITY DISCOVERY`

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

**4.5** The strategy universe is governed by this Article and by the verified
register in Annex A.

**(1) Option universe.** An underlying is eligible for option strategies only if
the venue lists a live, operational, two-sided European chain on it and the
owner has pinned that underlying in Annex A. At ratification Annex A contains
`BTC` and `ETH`; `XAUT` is deferred and not authorised. A listed chain that is
absent from Annex A is not tradable.

**(2) Perpetual role.** A perpetual future may be used as reference pricing, as
a hedge leg, or as the sole instrument of a directional parent when the
strategy's execution classes include `PERP`. A directional perpetual parent must
carry an explicit stop, a target and a maximum holding duration; its `R_plan` is
the stop loss and its `R_contract` is the full notional (a conservative bound,
not a claim that the contractual loss is capped). Long and short positions are
permitted. Funding paid or received accrues to the parent trade's net realised
P&L and to no separate ledger account. A perpetual is never treated as spot.

**(3) Settlement.** Options are European and cash-settled at the venue's
published expiry for that instrument. Settlement is read from `expiry_at`; no
fixed clock time is assumed.

**(4) No implied expansion.** Listing on the venue, inclusion in a watchlist, or
a passing liquidity test never authorises a contract. Authorisation is Annex A
AND §4.6.

**4.6** No candidate may reach the Sentinel or the matcher unless every leg
passes the frozen Liquidity Gate in `RISK_MANAGEMENT.md` §2B: instrument listed
and operational beyond the 15-minute settlement buffer; a two-sided quote whose
top-of-book resting size covers the required quantity; a quoted spread at or
below 5 bps of the underlying index; expiry turnover and open interest above
the frozen minima; leg open interest above the frozen minimum; and, for
perpetuals, the frozen turnover, open-interest, spread and funding bounds. An
unmeasurable leg fails closed. The Gate selects contracts; it never sizes,
scores or orders them. Its thresholds are frozen in `RISK_MANAGEMENT.md` and
change only by owner amendment.

**4.7** The universe may change only by an owner amendment to Annex A followed
by `make pin`. No environment variable, database row, feed message, score,
diagnostic, service flag or runtime state may add, remove or substitute an
underlying or contract class. A boot that finds Annex A inconsistent with the
code's accepted underlyings, or with the database's `underlying` constraints,
fails closed.


**4.8 Directional market intelligence.** Every completed five-minute bar
produces one structured assessment per instrument: `BULLISH`, `BEARISH`,
`NEUTRAL`, `RANGE`, `HIGH_VOLATILITY` or `INSUFFICIENT_DATA`, a 0–100
confidence score and the signed observations that produced it. An assessment is
never an order. A candidate still requires a strategy entry condition (a frozen
trigger or a documented assessment-derived entry), a structurally valid
contract, the Liquidity Gate, all Sentinel gates and a successful paper fill.
No BUY-on-green-candle or SELL-on-red-candle rule exists.

**4.9 Instrument classes.** The engine recognises `OPTION`, `PERP` and `SPOT`.
Each class has its own execution, accounting and settlement path. Spot is
cash-and-inventory accounted; perpetuals are margin-and-funding accounted;
options retain bounded payoff accounting. A class that is not authorised in
Annex A fails closed even when the venue lists it.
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

**7.1** The operational search target is **up to 50 legitimate paper-trade
entries per Asia/Kolkata calendar day** across all authorised underlyings and
all 20 strategies. IST is a fixed +05:30 boundary; the counter resets at 00:00
IST, not 00:00 UTC. The target is an operational objective, never a quota.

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

**8.5** The twelve gates and their thresholds are frozen in
`RISK_MANAGEMENT.md`: daily loss, drawdown, margin, net delta, portfolio and
per-strategy concurrency, tail risk, net vega, per-underlying concurrency,
directional concentration, single-underlying exposure and available cash. The
portfolio snapshot is rebuilt after every fill; a stale or missing snapshot is
a veto.

---

## ARTICLE IX — 24/7 HORIZONS AND HOLDING HOROLOGY

**9.1** Crypto trades 24/7/365. There is no arbitrary 15:15 IST cash square-off.

**9.2** Trades are governed by the venue's published settlement expiry for the
specific instrument and by the mandatory maximum holding horizon below. At
ratification Delta Exchange India settles BTC and ETH options at **12:00 UTC
(17:30 IST)** and XAUT options at **16:00 UTC**; the value is read from the
instrument's own `expiry_at`, never assumed from a fixed clock time.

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
| `DECISIONS.md` | ADR-001 to ADR-012 |
| Annex A (this document) | Verified instrument universe register |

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
| IV §4.5 | Annex A register check at boot; underlying allowlist parity test |
| IV §4.6 | Liquidity Gate unit tests; resolver rejects an ungated leg |
| IV §4.7 | Manifest pin; no runtime universe-write path |

---

## ANNEX A — VERIFIED INSTRUMENT UNIVERSE REGISTER

**Register version:** `A-1.0`
**Ratified:** 2026-11-19 with amendment `1.3.0`
**Evidence:** public-feed audit `DOC-SW-AUDIT-001`

A contract is tradable only if it appears in A.1 or A.2 **and** passes the
Liquidity Gate in §4.6. A.3 is explicitly not authorised.

### A.1 Option underlyings (European, cash-settled)

| Underlying | Chain | Verified expiries | Front-expiry 24h turnover | Front OI | Gate |
|---|---|---:|---:|---:|---|
| BTC | `C-BTC-*`, `P-BTC-*` | 7 | 1,742,479,668 USD | 520,481,985 USD | PASS |
| ETH | `C-ETH-*`, `P-ETH-*` | 7 | 302,089,473 USD | 145,992,966 USD | PASS |

### A.2 Perpetual hedge underlyings

Hedge or reference use only, per §4.5(2). No standalone perpetual thesis is
authorised.

| Underlying | Venue symbol | 24h turnover | OI | Spread | Gate |
|---|---|---:|---:|---:|---|
| BTC | `BTCUSD` | 1,354,406,801 USD | 48,512,821 USD | 0.08 bps | PASS |
| ETH | `ETHUSD` | 573,275,652 USD | 28,103,982 USD | 0.28 bps | PASS |
| SOL | `SOLUSD` | 99,970,528 USD | 14,507,034 USD | 1.49 bps | PASS |
| XRP | `XRPUSD` | 10,992,678 USD | 2,796,386 USD | 2.06 bps | PASS |

`SOL` and `XRP` have no listed option chain, so no option parent can currently
exist to hedge. Their authorisation is a register decision for the post-Phase-6
path; it does not create a tradeable candidate today.

### A.3 Listed but NOT authorised

| Underlying | Venue symbol | 24h turnover | Reason |
|---|---|---:|---|
| XAUT | `XAUTUSD` + options | — | chain exists but is outside the watchlist; 373 bps of premium spread; deferred |
| DOGE | `DOGEUSD` | 1,717,270 USD | fails L-7 turnover |
| BNB | `BNBUSD` | 1,319,344 USD | fails L-7 turnover |
| HYPE | `HYPEUSD` | 521,187 USD | fails L-7 turnover/OI |
| AVAX | `AVAXUSD` | 514,482 USD | fails L-7 turnover, 8.55 bps spread |
| PEPE | `1000PEPEUSD` | 405,831 USD | fails L-7 turnover |
| ADA | `ADAUSD` | 383,741 USD | fails L-7 turnover, 13.08 bps spread |
| SUI | `SUIUSD` | 71,796 USD | fails L-7 turnover |
| TRX | `TRXUSD` | 43,992 USD | fails L-7 turnover/OI |
| POL | `POLUSD` | 34,560 USD | fails L-7 turnover/OI |
| SHIB | `1000SHIBUSD` | 22,341 USD | fails L-7 turnover/OI, 7.84 bps spread |

`BTC_INR`, `ETH_INR`, `SOL_INR` and `XRP_INR` are spot only: no derivative
exists and spot is outside the engine. `USDTINR`, `USDCINR`, `USDCUSDT`,
`BTCUSDC` and `ETHBTC` are not listed on this venue.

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
statistics and no-retirement rule are unchanged.

**Amendment 1.3.0 (2026-11-19).** Article IV §4.5 is replaced to define the
instrument universe through a pinned verified-chain register (Annex A) rather
than a hard-coded BTC/ETH pair, and to state the exact role permitted to
perpetual futures. New §4.6 freezes the Liquidity Gate L-1…L-7 that forbids
dispatch from any contract failing the depth, spread, open-interest or turnover
tests in `RISK_MANAGEMENT.md` §2B. New §4.7 states that the universe may change
only by owner amendment and never at runtime. Article IX §9.2 is corrected:
Delta Exchange India settles BTC/ETH options at **12:00 UTC** and XAUT options
at **16:00 UTC**, so settlement is read from each instrument's own `expiry_at`
instead of a fixed 08:00 UTC assumption. Schedule A adds Annex A and corrects
the ADR range to ADR-012. Schedule B gains the corresponding enforcement rows.

**Rationale.** The owner requested expansion of the tradeable universe beyond
BTC and ETH. A public-feed audit of all 1,323 live Delta Exchange India products
(`DOC-SW-AUDIT-001`) found that (a) no altcoin option chain exists — options are
listed only on BTC, ETH and XAUT; (b) fourteen watchlist underlyings have a
perpetual, but only BTC, ETH, SOL and XRP clear 5M USD daily turnover, 1M USD
open interest and a 5 bps spread; (c) the existing pipeline enforced no
liquidity test at all, so a one-lot wide quote was a valid candidate. The
amendment therefore expands what *may* be traded only where the venue and the
Gate can prove tradability, and it makes the Gate a constitutional precondition
rather than an implementation detail. The owner adopted Variant B-0: exactly 20
strategies and 120 buckets are preserved; perpetuals remain hedge-only.

**Non-effect.** This amendment adds no private endpoint, no credential, no
order-routing path, no historical store and no strategy. It does not change the
20-strategy count, the 120 buckets, the R-multiple bands, the 50-trade ceiling
or the fail-closed Sentinel.

`1.3.0-LOCKED` is absolute until the next owner amendment.

**Amendment 2.0.0 (2026-11-20).** The owner authorises an active paper-trading
engine. This amendment is the constitutional basis for the code in
`app/domain/intelligence.py`, `app/domain/venue.py`, `app/engine/direct.py`,
`app/engine/position_manager.py`, `app/engine/funnel.py` and the expansions to
`app/engine/pipeline.py` and `app/orchestrator.py`. It supersedes only the
clauses named below; everything else in `1.3.0-LOCKED` remains in force.

1. **Directional market intelligence (Article IV §4.8).** A shared layer
   computes EMA 9/20/50/200, slopes and crossovers, VWAP distance, RSI, ADX/DI,
   MACD, ATR and volatility expansion, Bollinger Bands and bandwidth, candle
   anatomy, swing structure, support/resistance, breakout/breakdown, volume
   expansion and 15m/1h agreement for every closed five-minute bar. It emits the
   six states and a confidence score. It may supply a documented alternative
   entry condition, but it never sizes, approves, or submits a trade.
2. **Instrument classes (Article IV §4.9).** `OPTION`, `PERP` and `SPOT` are
   authorised subject to Annex A and the Liquidity Gate. Perpetuals may carry a
   standalone directional thesis with an explicit stop, target and holding cap;
   spot is long-inventory only in paper. XAUT and all other listed classes stay
   outside the register until a further amendment.
3. **Spot trading.** Spot is implemented with its own cash, inventory, quantity,
   fee and settlement accounting. The venue lists crypto/INR spot only. A live
   INR quote is converted at the statutory USDT/INR reference rate and the
   conversion is recorded; until that conversion is wired into a live routing
   decision the candidate fails closed. No synthetic fill or symbol is created.
4. **Perpetual trading.** Perpetuals are margin instruments: initial margin,
   maintenance margin, mark/index price, funding at 00:00/08:00/16:00 UTC,
   long and short positions and liquidation-distance metadata are explicit.
   Funding is accrued once per cycle and settled once at close. A perpetual is
   never accounted as spot.
5. **Fifty entries per IST day (Article VII §7.1).** The target is 50 legitimate
   entries per Asia/Kolkata calendar day across all authorised underlyings. It
   is an operational objective: if fewer valid opportunities exist, the engine
   reports the actual number and the rejection reasons. No gate is weakened and
   no trade is manufactured to reach it.
6. **Capacity (Article VIII §8.5).** The hard-coded eight-position bottleneck is
   replaced by a configurable capacity of 20 parents, with per-strategy 4 and
   per-underlying 8, and by portfolio-risk gates for delta, vega, margin, tail
   risk, directional concentration, single-underlying exposure and available
   cash. The increase is supported by `RISK_MANAGEMENT.md` §2C: at 10,000 USDT
   equity, 20 option parents whose bounded loss is ≤1% each consume ≤20% of the
   tail-risk budget, below the frozen 35% cap; linear parents use the full
   notional as a conservative bound. Capacity is not permission: every gate
   still applies, and the Sentinel may veto all 50.
7. **Automatic exit management (Article IX).** Every open parent is monitored on
   each lifecycle sweep independently of new-candle scanning. Stop-loss, profit
   target, trailing stop where authorised, family holding cap, expiry proximity,
   expiry settlement and forced risk-off exits are executable code. A position
   cannot remain open because the entry scanner stopped or the regime changed.
8. **Promotion/demotion lifecycle (Article VI).** The +10/−5 arithmetic is
   unchanged. Each tenth win or loss also writes an append-only `bucket_events`
   row (`PROMOTION` or `DEMOTION`) so the lifecycle is visible and auditable.
   Promotions and demotions never change lot size, risk limits, strategy
   eligibility or dispatch order, and negative experience never culls a
   strategy. `score_events.trade_id` remains unique, so a trade cannot be scored
   twice.
9. **Idempotency.** Every entry carries a unique `trade_id` and a separate
   `signal_key` for the original signal event. The signal key is unique in
   `signal_events`; the next closed bar is a new event. Duplicate signal keys
   are rejected without permanently blocking future legitimate opportunities.
10. **Rejection visibility.** Every stage writes a counter or an append-only
    event: candles evaluated, bullish/bearish assessments, signals, candidates,
    contract/liquidity/Sentinel/duplicate rejections, entries, exits, wins,
    losses, scratches, promotions and demotions. The dashboard reads these
    persisted counters; rejected candidates are never hidden.

**Rationale.** A live audit found that the engine never dispatched ETH, SOL or
XRP, keyed market views by venue symbol while the resolver looked them up by
underlying, reused a single trade id per expiry, counted the day in UTC, and had
no executable stop or target. Those were implementation defects, not risk
controls. The amendment fixes the defects while preserving paper-only
execution, the 20×6 accounting space, the R-multiple classifier, the Sentinel's
absolute veto and the fail-closed posture.

**Non-effect.** This amendment adds no private endpoint, credential, live
order-routing path, historical store or additional strategy. The 20-strategy and
120-bucket counts are unchanged. No statistical metric may override the
Sentinel. `2.0.0-LOCKED` is absolute until the next owner amendment.

**Amendment 3.0.0 (2026-11-20).** The owner authorises a venue-independent,
multi-asset paper engine. This amendment supersedes only the clauses it names;
the paper-only isolation, the 20×6 scoring space, the R classifier and the
Sentinel veto remain in force.

1. **Venue independence (Article I).** Public read-only adapters may connect to
   more than one approved venue. Delta Exchange India remains the option venue;
   Binance public spot and USDⓈ-M futures are approved for discovery, reference
   and paper execution. No private endpoint, credential, order route, deposit or
   withdrawal is added. A venue may be disabled by configuration or health
   status without stopping the engine.
2. **Automatic discovery (Article IV §4.5/§4.7).** Instruments are discovered
   from venue metadata, namespaced by exchange, and persisted with symbol,
   class, base/quote currency, tick, lot, minimum size, precision, multiplier,
   expiry, status, fees, margin/funding, data quality, paper/live eligibility and
   verification time. A four-asset CHECK is no longer a storage constraint; the
   persisted `universe_assets` table and the runtime register are the authority.
   XAUT remains outside the register.
3. **Instrument classes.** `OPTION`, `PERP`, `FUTURE` and `SPOT` are authorised
   where the venue lists them and the Liquidity Gate can measure them. Dated
   futures settle at their own expiry and pay no funding. Spot is cash and
   inventory; perpetuals are margin and funding; options retain bounded payoff.
4. **Multi-currency wallet (Article I and Article IX).** An internal wallet
   records INR paise, USDT/USD micro-units and crypto base units per exchange.
   Internal transfers, conversions, fees, funding, TDS and P&L are append-only
   ledger events. The wallet is not a claim on an exchange balance and never
   implies a real deposit or withdrawal facility. Consolidated valuation is in
   INR using verified marks and the statutory USDT/INR rate.
5. **Universal opportunity engine (Article IV).** Market intelligence is
   separate from strategy selection. Every eligible instrument is assessed; the
   opportunity engine matches compatible strategies, builds executable entry,
   stop, target and expected net R/R, ranks candidates across the universe and
   submits them sequentially to the Liquidity Gate and Sentinel. Ranking is
   structural (confidence, expected R, liquidity); historical statistics never
   override a gate.
6. **Strategy-instrument learning (Article VI).** Performance is recorded by
   strategy, instrument, exchange, direction, regime and timeframe in
   `strategy_instrument_stats` and immutable `combination_outcomes`. A
   combination may be marked verified only after at least 30 observations, at
   least 5 distinct trading days, positive after-cost expectancy, out-of-sample
   evidence and a multiple-comparison correction. No automatic sizing, no
   Sentinel override and no strategy culling follow from a score.
7. **Dynamic capacity (Article VIII).** Capacity is configurable and bounded by
   portfolio delta, vega, margin, tail risk, directional and single-underlying
   concentration, correlation, liquidity and available cash. The initial cap is
   20 concurrent parents, 4 per strategy and 8 per underlying. An increase
   requires a documented risk calculation and Sentinel approval.
8. **Fifty entries (Article VII).** The initial ceiling remains 50 legitimate
   parent entries per Asia/Kolkata day. Multiple legs are one parent. Signals and
   rejections are not entries. No forced trading, no duplicate entries, no
   weakened gate.
9. **Realistic execution.** The paper matcher supports depth-level VWAP,
   spread, slippage, fees, GST, TDS, funding, partial fills and pro-rata
   multi-leg scaling. A partial parent is internally consistent: every leg is
   filled at the same scale and the unfilled remainder is not invented. A
   perpetual is liquidated when mark price crosses the stored liquidation
   distance; a stop is never assumed to fill first. Capacity is recycled only
   after the execution ledger confirms the exit.
10. **Correlation-aware risk.** Portfolio gates include gross/net exposure by
    underlying and a configurable correlated-bucket cap. Positions in the same
    underlying across venues share the underlying delta, exposure and tail-risk
    budget.
11. **Eligibility and suspension.** A delisted, suspended, non-operational or
    stale instrument is marked inactive or `DEGRADED` and cannot dispatch.
    Exchange health, consecutive failures and last successful discovery are
    persisted and rendered. A venue outage fails closed for that venue while
    other venues continue.
12. **Provenance and fail-closed.** Every order carries a stable `trade_id`,
    `signal_key`, exchange, instrument, strategy, regime, assessment, rank and
    exit reason. Missing quotes, stale marks, unknown metadata, incomplete
    ledgers or an unverified fill are rejects, never permissive defaults.

**Non-effect.** No live order routing, credential, private endpoint, real
deposit/withdrawal or additional strategy identity is created. The 20 strategy
IDs and 120 buckets are unchanged. `3.0.0-LOCKED` is absolute until the next
owner amendment.
