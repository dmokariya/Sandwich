# SANDWICH — PROJECT OVERVIEW

**Document ID:** `DOC-SW-OVERVIEW-001`  
**Version:** `1.1.0-DRAFT`  
**Status:** `OWNER BASELINE — PENDING RATIFICATION`  
**Phase:** `0.1.1-INIT`

---

## 1. MISSION

Sandwich is a deterministic, local paper-execution engine for Indian index
options. It exists to evaluate a fixed set of defined-risk structures against a
fixed taxonomy of market regimes, using read-only market data and integer-paise
simulation. It cannot route a live order.

The system learns forward, not backward: every closed paper trade updates an
isolated experience bucket. Historical data is capped at seven calendar days and
is never used to fit or optimise a strategy.

> Quantitative discretion still open is recorded in `OPEN_QUESTIONS.md`.
> It is never defaulted silently in code.

---

## 2. RESOLVED BASELINE

| Dimension | Resolution |
|---|---|
| Venue | NSE indices via read-only Zerodha Kite endpoints |
| Universe | NIFTY 50, BANKNIFTY, FINNIFTY |
| Instruments | European-style, cash-settled index options (`CE` / `PE`) |
| Session | 09:15–15:30 IST, intraday only |
| Pre-market | 08:30–09:00 IST instrument sync and warm-up |
| Entry freeze | 14:45 IST |
| Terminal square-off | 15:15 IST |
| Ledger seal | 15:30 IST |
| Overnight positions | Zero |
| Strategy matrix | Exactly 20 strategies × 6 regimes = 120 buckets |
| Daily hunting target | 50 paper trades; never a forced quota |
| Risk authority | Layer 4 Sentinel, unconditional veto |
| Lookback | 7 calendar days; ≤ 375 five-minute bars |
| Warm-up | 160 bars |
| Currency | Integer paise only |
| Runtime | `http://localhost:6262` / `127.0.0.1:6262` only |

---

## 3. FORWARD-LEARNING MODEL

Sandwich does not backtest. It observes the next closed five-minute bar, builds a
regime classification from indicators inside the seven-day window, evaluates the
strategies eligible for that regime, submits candidates to the risk sentinel, and
records the outcome of any paper trade after all legs close.

The **experience score** is deliberately decoupled from money:

- every `(strategy, regime)` pair is an isolated bucket;
- ten wins produce `+10` score points and reset the win counter;
- ten losses produce `-5` score points and reset the loss counter;
- exact-zero scratches touch neither counter nor score;
- a negative score never retires a strategy.

The score measures operational repeatability, not profitability. It is not a
Sharpe ratio, an expected return, or permission to bypass risk.

---

## 4. SEARCH MECHANICS AND THE 50-TRADE TARGET

The daily target is **50 paper trades**, described as a hunting ceiling. It is
never a forced quota. When setups are sparse, the dashboard reports the shortfall
and the exact halt reason. The system must never:

- force a low-conviction entry to reach 50;
- fabricate a quote, fill or signal;
- override a risk veto to improve the count.

Risk veto precedence is absolute: `Layer 4 veto > 50-trade target`.

---

## 5. OPERATIONAL RUNTIME

| Item | Value |
|---|---|
| Address | `http://localhost:6262` |
| Bind | `127.0.0.1:6262` |
| Port policy | `APP_PORT` must be `6262`; any other value is refused |
| Busy port | Hard exit; never fall back |
| Exposure | Loopback only |
| Persistence | Local SQLite, WAL, `synchronous = FULL` |
| Time | ISO-8601 UTC; session logic in IST |
| Dashboard | Read-only in `POWER_OFF` except explicit power-on |

The dashboard has no automatic polling in `POWER_OFF`. Telemetry is on demand;
any live stream is lifecycle-gated (ADR-002).

---

## 6. RESOURCE FOOTPRINT

- **`POWER_OFF`:** zero application CPU, zero background workers, zero polling
  loops, zero retrying sockets. The process blocks on the listening socket.
- **`POWER_ON`:** database and read-only ingestion available; scanning paused.
- **`AUTOTRADER_RUNNING`:** the only state permitted to own evaluation workers.
- **`TAKE_BREAK`:** scanning paused; open positions require explicit disposition.

Per-request HTTP handling uses short-lived daemon threads. No thread survives the
request, and no scheduler exists in the scaffold.

---

## 7. PROCESS LIFECYCLE & POWERSTATION COMPATIBILITY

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

## 8. PHASE STATUS

| Area | State |
|---|---|
| Governance documents | Owner baseline, pending ratification |
| Runtime shell, port, PowerGate, SQLite harness | Implemented scaffold |
| 20-strategy contracts and 6-regime waterfall | Specified in `ARCHITECTURE.md`; implementation pending |
| Cost/friction engine | Specified; implementation pending |
| Layer 4 Sentinel | Specified; implementation pending |
| Instrument master, tick ingestion, paper execution | Pending |
| Live order routing / backtesting | Prohibited |

---

## 9. SUCCESS CRITERIA

Phase 1.1 is complete when:

- the five governance documents are mirrored byte-identically and hash-pinned;
- `make verify` passes;
- `make test` passes;
- the resolved baseline is recorded without contradicting any law;
- residual discretion is listed in `OPEN_QUESTIONS.md`;
- no live order path, backtest engine or premature domain implementation exists.
