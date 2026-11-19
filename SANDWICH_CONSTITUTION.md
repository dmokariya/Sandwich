# SANDWICH — CONSTITUTION

**Document ID:** `DOC-SW-CONST-001`  
**Version:** `2.0.0-DRAFT`  
**Status:** `OWNER BASELINE — CRYPTO PIVOT, PENDING RATIFICATION`  
**Phase:** `0.2.0-INIT — DELTA INDIA CRYPTO DERIVATIVES`

This document is the supreme law of Sandwich. On ratification it is frozen and
hash-pinned in `protected.manifest.json`. Any code, strategy, schedule or
calculation that contradicts it is an architectural regression.

---

## PREAMBLE

Sandwich is a deterministic, local paper-execution engine for crypto derivatives
on **Delta Exchange India**. It consumes read-only public market data, evaluates
a fixed matrix of twenty strategies across six regimes, and simulates execution
with integer accounting. It cannot send a live order, deposit, withdraw, or use a
private trading key.

The domain is exclusively crypto derivatives: **BTC and ETH options** and
**perpetual futures** used only for reference pricing or synthetic delta hedging.

---

## LAW 1 — PUBLIC-DATA ISOLATION

**1.1** Sandwich is a simulated paper environment only.

**1.2** The only permitted network surfaces are public, read-only Delta Exchange
India endpoints:

```text
REST       https://api.india.delta.exchange
WebSocket  wss://socket.india.delta.exchange
```

**1.3** Permitted data: L2 order book, public trades, mark price, index price,
open interest, funding rates, instrument specifications and public candles.

**1.4** The following are hard-blocked:

- any private execution endpoint;
- any order placement, modification or cancellation endpoint;
- deposit or withdrawal APIs;
- API keys, secrets or signing material with trading, transfer or withdrawal
  privileges;
- any credential file or environment value that could authorise a private action.

**1.5** If a credential with private privileges is detected, boot fails closed and
the credential is never logged or archived.

**1.6** Any proposal to add live capability is a constitutional amendment, never a
configuration change.

---

## LAW 2 — ZERO BACKTESTING

**2.1** Backtesting, forward testing, walk-forward optimisation, historical
curve-fitting, parameter search against historical outcomes and retroactive
fitting are prohibited.

**2.2** A module with those capabilities may not be merged even if disabled.

**2.3** Learning is forward-only. Closed paper outcomes update the experience
scorecard; they never refit historical signals.

**2.4** No bulk historical candle store may exist beyond the Law 3 window.

---

## LAW 3 — SEVEN-CALENDAR-DAY CRYPTO MEMORY

**3.1** The inviolable lookback boundary is **seven calendar days** before the
evaluation timestamp (UTC).

**3.2** Crypto trades continuously. At five-minute resolution the ceiling is:

```text
7 days × 24 hours × 12 bars/hour = 2,016 bars
```

**3.3** Warm-up is **160 consecutive five-minute bars** (about 13 hours 20
minutes). Until 160 bars and at least 20 ATR-percentile samples exist, the
classifier returns `INSUFFICIENT_DATA` and blocks new entries.

**3.4** The ceiling is enforced in SQL at ingestion and in memory before
indicator evaluation. It is not an environment variable, strategy input or
runtime toggle.

**3.5** No forming bar may be read. Evaluation is idempotent per
`(instrument_symbol, candle_open_at)`.

**3.6** A window that exceeds the cap is refused and audited. Silent truncation,
gap fabrication, extrapolation and substitution are prohibited.

---

## LAW 4 — FIXED TWENTY-BY-SIX CRYPTO MATRIX

**4.1** Exactly **twenty (20)** strategies and exactly **six (6)** regimes exist.

**4.2** The learning matrix is exactly **20 × 6 = 120 isolated buckets**. No
pooling, cross-normalisation or cross-averaging is permitted.

**4.3** No runtime addition, removal, retirement or replacement of a strategy or
regime is permitted. A negative score never culls a strategy.

**4.4** Strategies are bounded options payoff structures with
`L_max < ∞`, mapped to **BTC and ETH** options. Naked short options are
prohibited.

**4.5** Perpetual futures may be referenced for underlying price or used as a
synthetic delta hedge. They may not be traded as a standalone directional
strategy. Perp exposure counts toward every risk limit.

**4.6** Contract symbols follow the venue format, for example
`C-BTC-90000-261120` and `P-ETH-3200-261120`. Strike width, lot size, tick size
and multiplier are read from instrument metadata; no legacy fiat constant is
hard-coded.

**4.7** A trade is attributed irrevocably to the regime active at entry. Later
regime changes are observational metadata and never reassign the bucket.

---

## LAW 5 — INTEGER ACCOUNTING

**5.1** All monetary and base-asset values are stored as integers.

| Denomination | Column suffix | Scale |
|---|---|---|
| INR settlement | `*_paise` | 1 INR = 100 paise |
| USDT settlement | `*_micro_usdt` | 1 USDT = 1,000,000 micro-USDT |
| BTC base quantity | `*_satoshi` | 1 BTC = 100,000,000 satoshi |

**5.2** `REAL`, `FLOAT` and `DOUBLE` are banned from financial and asset columns.
No `REAL` column may exist in the ledger schema.

**5.3** In-memory money uses fixed-point decimal arithmetic, quantised to the
declared atomic unit with `ROUND_HALF_UP`. Floating point is permitted only at the
terminal rendering boundary.

**5.4** A row declares exactly one settlement currency. USDT and INR values may
not be mixed in one column, trade or ledger entry without an explicit conversion
recorded at the settlement mark.

**5.5** Funding rates are dimensionless and stored as `rate × 10^8` in an integer
`funding_rate_e8` field; they are not money.

**5.6** Timestamps are ISO-8601 UTC. IST is a presentation timezone, not a
storage timezone.

---

## LAW 6 — SENTINEL HEGEMONY

**6.1** Layer 4 Risk Sentinel holds an unconditional veto over every candidate,
paper order, quota and learning recommendation.

**6.2** Risk authority is out-of-band. Strategy and scoring code cannot invoke,
edit, queue past or reinterpret a veto.

**6.3** Resolved crypto limits:

| Check | Limit |
|---|---|
| Daily net loss per synthetic epoch | 5.0% of start-of-epoch equity; absolute ceiling is a versioned risk parameter |
| Trailing drawdown | 10.0% of high-water equity |
| Margin utilisation | ≤ 80.0%; ≥ 20.0% buffer |
| Concurrent positions | ≤ 8 portfolio; ≤ 2 per strategy |
| Net directional delta | ≤ 2.50 normalised contracts per underlying |
| Aggregate tail risk | ≤ 35.0% of equity per underlying |
| Mark/index divergence | veto above 1.0% absolute divergence or oracle stale > 5 s |
| Funding cycle exposure | accrued at 00:00, 08:00 and 16:00 UTC; included in risk equity |
| Volatility/vega guard | versioned crypto parameter; no fiat-currency constant is carried |

**6.4** A missing, failed, stale or indeterminate risk verdict means **no entry**.

**6.5** Risk veto precedence is absolute. There is no forced daily trade quota.
The hunting ceiling is a configurable operational limit, never a reason to force
a low-conviction entry or fabricate a fill.

**6.6** Every verdict is append-only and recorded before dependent execution.

---

## LAW 7 — CONTINUOUS 24/7 LIFECYCLE

**7.1** Crypto trades 24 hours a day, 365 days a year. There is no daily market
open or close, no 14:45 entry blackout and no 15:15 forced liquidation.

**7.2** Two clocks govern the application:

| Clock | Boundary | Purpose |
|---|---|---|
| Synthetic accounting epoch | 00:00 UTC (05:30 IST) daily | Ledger seal, risk-equity reset, daily reporting |
| Contract settlement | 08:00 UTC (13:30 IST) per Delta expiry cycle | Option expiry settlement / close |
| Perpetual funding | 00:00, 08:00, 16:00 UTC | Funding accrual |

**7.3** Positions may be held across multiple synthetic epochs. Options may be
held to contract expiry; settlement is mandatory at expiry. Perpetuals have no
expiry but accrue funding at each cycle.

**7.4** There is no blanket overnight prohibition. An expiring option must be
settled or explicitly closed before its contract expiry; the engine must not
carry an expired contract.

**7.5** `POWER_OFF` is refused while any position has `status <> 'CLOSED'`.

**7.6** `POWER_OFF` is inert: zero application CPU, zero background workers, zero
polling loops, zero open sockets and zero reconnect attempts.

**7.7** The local runtime binds only `127.0.0.1:6262`; any other port is refused
and a busy port is a hard exit.

---

## SCHEDULE A — RESOLVED VENUE PARAMETERS

| Parameter | Resolution |
|---|---|
| Exchange | Delta Exchange India |
| REST | `https://api.india.delta.exchange` |
| WebSocket | `wss://socket.india.delta.exchange` |
| Access | Public, read-only only |
| Underlyings | BTC, ETH |
| Instruments | European cash-settled Calls/Puts; perpetual futures for reference/hedge |
| Settlement | USDT or INR as supported by the contract |
| Symbol example | `C-BTC-90000-261120` |
| Accounting epoch | 00:00 UTC daily |
| Contract settlement | 08:00 UTC per expiry cycle |
| Funding | 00:00 / 08:00 / 16:00 UTC |
| Strategy count | Exactly 20 |
| Regime count | Exactly 6 |
| Learning buckets | Exactly 120 |
| Lookback | 7 calendar days; ≤ 2,016 five-minute bars |
| Warm-up | 160 bars; 20 ATR-percentile samples |
| Overnight holds | Permitted; contracts settle at expiry |
| Runtime | `127.0.0.1:6262` |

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

## SCHEDULE C — FEES, TAXES AND FUNDING

- Exchange maker/taker fees are versioned Delta India parameters, not hard-coded
  constants.
- GST is 18% of applicable exchange/brokerage fees.
- TDS under Section 194S is 1% where applicable; the exact derivative scope and
  base are versioned configuration.
- The 30% VDA flat-tax rate is a reporting provision on gross positive paper P&L;
  it is not silently deducted from net trading P&L.
- Perpetual funding is accrued at each 8-hour cycle.
- Slippage is applied once, inside the fill price, using L2 depth.
- No legacy fiat statutory schedule is carried.

---

## SCHEDULE D — ENFORCEMENT

| Law | Enforcement |
|---|---|
| 1 — public-data isolation | Private-endpoint token scan; no credential use; code review |
| 2 — no overfitting | Capability-token scan; architecture review |
| 3 — seven-day memory | SQL ingestion cap, memory bound, doctrine tests |
| 4 — fixed matrix | 20 strategies, 6 regimes, 120 seeded buckets; registry test |
| 5 — integer accounting | Schema verifier; no `REAL`; decimal rounding tests |
| 6 — sentinel hegemony | Out-of-band sentinel; append-only risk events; fail-closed gate |
| 7 — continuous lifecycle | Epoch/settlement/funding scheduler; power guard; zero-socket check |

Active Phase 1 gates: protected hashes, mirror parity, public-data isolation,
schema sync, legacy-venue scrub, zero-background scan, port pin and secret scan.

---

## SCHEDULE E — RESIDUAL PENDING ITEMS

The following are not laws and remain open in `OPEN_QUESTIONS.md`:

- exact Delta India maker/taker rates, caps and effective dates;
- exact TDS applicability and base for each derivative type;
- crypto L2 slippage-impact calibration;
- mark/index divergence calibration beyond the baseline guard;
- funding accrual sign and rounding for every contract;
- BTC/ETH strike-width, lot, tick and multiplier defaults;
- multi-day hold and expiry-settlement edge cases;
- crash recovery after `SIGKILL`;
- fragmented tick-packet handling;
- 30% VDA reporting presentation;
- `TAKE_BREAK` disposition modal implementation.

No unresolved item may be silently defaulted in code.

---

## AMENDMENT

This Constitution changes only by explicit owner amendment, with a recorded
rationale, updated mirrors, `make pin`, and passing `make verify` and
`make test`. Until ratification it remains `2.0.0-DRAFT`.
