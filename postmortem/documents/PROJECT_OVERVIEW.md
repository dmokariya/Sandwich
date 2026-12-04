# SANDWICH — PROJECT OVERVIEW

**Document ID:** `DOC-SW-OVERVIEW-001`  
**Version:** `3.2.0-LOCKED`  
**Status:** `PERMANENT — CRYPTO OPTIONS FREEZE`  
**Phase:** `0.2.0-INIT`

---

## 1. MISSION

Sandwich is a deterministic, local paper-execution engine for crypto
derivatives on **Delta Exchange India**. It evaluates a fixed set of defined-risk
BTC/ETH option structures against a fixed regime taxonomy, using public read-only
market data and integer simulation. It cannot route a live order, move funds, or
use a private trading key.

Learning is forward-only. Every closed paper trade updates one isolated
experience bucket. Historical data is capped at seven calendar days and is never
used to fit or optimise a strategy.

---

## 2. RESOLVED BASELINE

| Dimension | Resolution |
|---|---|
| Exchange | Delta Exchange India |
| REST | `https://api.india.delta.exchange` |
| WebSocket | `wss://socket.india.delta.exchange` |
| Access | Public market data only; no private execution or transfer API |
| Underlyings | BTC, ETH |
| Instruments | Delta options/perps/INR spot; Binance USDT spot, perpetuals and dated futures; paper USDT-equivalent multi-venue accounting |
| Settlement | USDT or INR per contract metadata |
| Symbol format | `C-BTC-90000-261120`, `P-ETH-3200-261120` |
| Trading calendar | 24/7/365 |
| Synthetic accounting epoch | 00:00 UTC daily (05:30 IST) |
| Contract settlement | The instrument's published expiry (BTC/ETH 12:00 UTC / 17:30 IST) |
| Perpetual funding | 00:00 / 08:00 / 16:00 UTC |
| Overnight / multi-day holds | Permitted; contracts settle at expiry |
| Strategy matrix | Exactly 20 strategies × 6 regimes = 120 buckets |
| Lookback | 7 calendar days; ≤ 2,016 five-minute bars |
| Warm-up | 160 five-minute bars (≈ 13 h 20 min) |
| Hydration | Public REST 7-day fetch on POWER_ON; retry on the next sweep; failure leaves `INSUFFICIENT_DATA` |
| Currency scales | paise (INR), micro-USDT (USDT), satoshi (BTC base) |
| Runtime | `http://localhost:6262` / `127.0.0.1:6262` only |

---

## 3. INSTRUMENTS AND CONTRACT METADATA

Sandwich authorises, by owner amendment 2.0.0:

- **BTC and ETH options** — European cash-settled calls and puts;
- **BTC, ETH, SOL and XRP perpetuals** — reference pricing, hedge legs, or a
  standalone directional parent with an explicit stop, target and holding cap;
- **BTC/ETH/SOL/XRP spot against INR** — paper USDT-equivalent cash/inventory
  accounting. Live INR routing is fail-closed until the statutory conversion is
  wired; see `INSTRUMENT_UNIVERSE.md`.

Contract strike width, tick size, lot size, multiplier, settlement currency,
quote currency and expiry are read from Delta instrument metadata. No BTCETH or
USDTINR pair is listed; the capability matrix reports that honestly. The strategy layer uses a width
unit `W` derived from that metadata; no legacy fiat constant is hard-coded.

Contract symbols follow the venue format. The engine must never synthesize a
symbol, strike or expiry that is absent from the validated instrument cache.

---

## 4. CONTINUOUS SESSION MODEL

Crypto does not have a daily market close. Sandwich therefore uses two clocks:

1. **Synthetic accounting epoch — 00:00 UTC daily.** The ledger is sealed, the
   risk day resets, daily reporting closes, and the next epoch opens. This is an
   accounting boundary, not a trading halt.
2. **Contract settlement — the instrument's published expiry.** Expiring
   options are settled or closed; no expired contract may be carried. At
   ratification BTC/ETH options settle at 12:00 UTC (17:30 IST).

Perpetual funding is accrued at **00:00, 08:00 and 16:00 UTC**. Funding is part of
risk equity and P&L; it is not a cosmetic report line.

Positions may be held across epochs and across days. There is no 14:45 entry
blackout and no 15:15 forced liquidation. Expiring options must settle; perps may
remain open subject to risk limits.

---

## 5. FORWARD-LEARNING MODEL

Sandwich does not backtest. It observes closed five-minute bars, classifies one of
six regimes from indicators inside the seven-day window, evaluates the strategies
eligible for that regime, submits every candidate to Layer 4, and records the
outcome after the paper trade closes.

The experience score is deliberately decoupled from money:

- every `(strategy, regime)` pair is an isolated bucket;
- ten wins produce `+10` score points and reset the win counter;
- ten losses produce `-5` score points and reset the loss counter;
- outcome classification uses the post-cost R-multiple: WIN at `R_i >= +0.35`,
  SCRATCH in `[-0.10, +0.35)`, LOSS below `-0.10`;
- a missing or non-positive `R_plan` fails closed;
- scratches touch neither counter nor score;
- a negative score never retires a strategy and never changes its dispatch
  position;
- candidate eligibility and order are structural (registry order), never
  statistical;
- win rate, R-multiple, LCB, sample size, variance and standard deviation are
  observational only;
- technical triggers are evaluated on an independent synchronized closed-bar
  `MarketView` per underlying; a candidate needs both the trigger and the frozen
  structural contract.

The score measures operational repeatability, not profitability. It is not a
return forecast and it never grants risk permission.

---

## 6. RISK POSTURE

Layer 4 Risk Sentinel is out-of-band and has unconditional veto. It is adapted to
crypto volatility:

- daily net loss cap: 5.0% of start-of-epoch equity;
- trailing drawdown: 10.0% of high-water equity;
- margin utilisation: ≤ 80.0%;
- concurrent positions: ≤ 8 portfolio, ≤ 2 per strategy;
- net directional delta: ≤ 2.50 normalised contracts per underlying;
- aggregate tail risk: ≤ 35.0% of equity per underlying;
- net vega: 5,000,000 micro-USDT (5.00 USDT) per 1.0 vol point; unset cap = fail-closed;
- mark/index divergence: veto above 1.0% or stale oracle > 5 s;
- funding and perpetual exposure included in equity and tail risk.

Sizing is locked at one baseline contract per parent trade. A missing, stale or
indeterminate verdict is a veto. The daily **50-trade hunting ceiling** is
strictly subordinate to every gate; no low-conviction entry or fabricated fill
is permitted to meet it.

Maximum holding horizon by family: scalp 30 min; momentum 4 h; directional
spread 8 h; range/theta 12 h; volatility event 4 h; calendar 72 h or near-expiry
settlement. Non-calendar families exit by `min(family cap, expiry − 15 min)`.

---

## 7. FEES AND TAXES

- Delta option taker: `min(0.0003 × notional_underlying, 0.10 × option_premium)`.
- Delta option maker: Tier 1 same cap (`0.0003`); tier 2 `0.0002` only by explicit schedule.
- GST is 18% of applicable exchange/brokerage fees.
- TDS under Section 194S is a 1% reserve on gross positive transfer settlement where applicable; it is held out-of-band, excluded from margin, and net capital is reported post-TDS.
- The 30% VDA flat-tax rate is a reporting provision on gross positive paper P&L;
  it is not silently deducted from net trading P&L.
- Perpetual funding is accrued every 8 hours.
- Slippage is applied once inside the fill using L2 depth.
- No legacy fiat statutory schedule is carried.

Exact rates, caps and effective dates remain owner-verifiable parameters in
`OPEN_QUESTIONS.md`.

---

## 8. OPERATIONAL RUNTIME

| Item | Value |
|---|---|
| Address | `http://localhost:6262` |
| Bind | `127.0.0.1:6262` |
| Port policy | `APP_PORT` must be `6262`; any other value is refused |
| Busy port | Hard exit; never fall back |
| Exposure | Loopback only |
| Persistence | Local SQLite, WAL, `synchronous = FULL` |
| Time | ISO-8601 UTC; IST is presentation only |
| Dashboard | Controls: autotrader and break; `POWER_OFF` is PowerStation-only |

The dashboard has no automatic polling in `POWER_OFF`. Telemetry is on demand;
any live stream is lifecycle-gated (ADR-002).

On boot the engine passes through `POWER_ON` and lands in
`AUTOTRADER_RUNNING`; an external `POWER_ON` command does the same. `POWER_ON`
is a transient step, not an operating mode, so the autotrader is always on while
the application is powered. `POWER_OFF` remains the explicit idle state and is
still refused while any position is open.

---

## 9. RESOURCE FOOTPRINT

- **`POWER_OFF`:** zero application CPU, zero background workers, zero polling,
  zero open sockets, zero reconnect attempts.
- **`POWER_ON`:** database and public ingestion available; scanning paused.
- **`AUTOTRADER_RUNNING`:** the only state permitted to own evaluation workers.
- **`TAKE_BREAK`:** scanning paused; open positions require explicit disposition.

Per-request HTTP handling uses short-lived daemon threads. No thread survives the
request, and no scheduler exists in the scaffold.

---

## 10. PROCESS LIFECYCLE & POWERSTATION COMPATIBILITY

Sandwich is a foreground process managed by PowerStation. It does not
self-daemonize and never starts a second server.

| Event | Contract |
|---|---|
| Start | PowerStation launches `make run` / `python3 -m app.main` |
| Startup checks | Settings, port 6262, protected hashes, SQLite schema |
| Ready signal | `listening: http://127.0.0.1:6262` on stdout |
| Health | `GET /api/health` |
| Stop | `SIGTERM` or `SIGINT` |
| Shutdown | Stop accepting, mark `shutdown_clean = 1`, close SQLite, exit `0` |
| Config/integrity failure | Exit `1` before serving |
| Busy port | Exit `3`; no fallback |

---

## 11. PHASE STATUS

| Area | State |
|---|---|
| Governance documents | Crypto baseline, pending ratification |
| Runtime shell, port, PowerGate, SQLite harness | Implemented scaffold |
| Crypto schema, integer scales and 002 ledger migration | Implemented in Phase 2 Step 1 |
| G0–G7 regime classifier | Implemented in Phase 3.1 |
| 20 BTC/ETH bounded strategy contracts | Implemented in Phase 3.2 |
| Strategy signal evaluation | Pending |
| Delta read-only REST/WS adapter | Implemented in Phase 2 Step 2 |
| Live ingestion worker | Pending |
| PowerStation state webhook | Implemented in Phase 2 Step 3 |
| Layer 4 Sentinel | Implemented in Phase 3.3 |
| Experience scorecard | Implemented in Phase 4.1 |
| Synthetic paper matcher | Implemented in Phase 4.2 |
| Session horology | Implemented in Phase 4.3 |
| Candidate dispatch pipeline | Implemented in Phase 4.4 |
| Live orchestration | Implemented in Phase 5.1 |
| Visual identity assets | Implemented in Phase 5.2 |
| Reactive dashboard | Implemented in Phase 5.3 |
| Live bootstrap and cutover | Implemented in Phase 5.4 |
| Fee/tax/funding engine | Specified; implementation pending |
| Paper multi-leg execution | Pending |
| 120-bucket ledger, score events, candle horizon | Implemented in Phase 2 Step 1 |
| Private execution / deposits / withdrawals | Prohibited |

---

## 12. SUCCESS CRITERIA

- the five governance documents are mirrored byte-identically and hash-pinned;
- the physical schema supports the Annex A register, settlement currencies and
  integer scales;
- `make verify` and `make test` pass;
- no legacy venue or broker residue remains in tracked files;
- no private execution path, deposit/withdrawal path or backtest engine exists;
- residual crypto parameters are listed in `OPEN_QUESTIONS.md`.
