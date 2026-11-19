# SANDWICH — DECISIONS

**Document ID:** `DOC-SW-DEC-001`  
**Version:** `3.0.0-DRAFT`  
**Status:** `OWNER BASELINE — CRYPTO PIVOT, PENDING RATIFICATION`  
**Phase:** `0.2.0-INIT`

Architectural Decision Records are append-only. A superseded decision is marked
`SUPERSEDED` and linked to its replacement; it is never rewritten away.

> **Domain pivot:** the legacy fiat-equity baseline is withdrawn. ADR-003 and
> ADR-004 below are the active Delta Exchange India decisions. ADR-005–007 are
> foundational invariants retained across the pivot. ADR-008 records residual
> discretion.

| ADR | Title | Status |
|---|---|---|
| ADR-001 | Language runtime and concurrency model | Accepted (Phase 2) |
| ADR-002 | Telemetry: SSE vs WebSockets | Accepted (Phase 2) |
| ADR-003 | Delta Exchange India public gateway and 24/7 sessions | Accepted |
| ADR-004 | Crypto fee, tax and funding engine | Accepted |
| ADR-005 | Independent identity and port 6262 | Accepted (foundational) |
| ADR-006 | Integer-only multi-asset storage | Accepted (foundational) |
| ADR-007 | Terminal position predicate | Accepted (foundational) |
| ADR-008 | Residual crypto parameters | Open |

---

## ADR-001 — LANGUAGE RUNTIME AND CONCURRENCY MODEL

**Status:** Accepted for Phase 2  
**Date:** 2026-11-19  
**Supersedes:** none

### Context

Sandwich must ingest public Delta Exchange India data, build five-minute bars,
classify six regimes, evaluate twenty BTC/ETH structures, authorize every
candidate through an out-of-band risk sentinel, and write multi-leg paper trades
atomically. It is a single local daemon and must be near-zero CPU in `POWER_OFF`.

### Decision

1. Runtime: **Python 3.11+**, standard library first.
2. Network I/O: one `asyncio` loop for public REST/WebSocket ingestion, reconnects
   and lifecycle timers.
3. Evaluation: one bounded worker task for regime and strategy computation.
4. Persistence: one SQLite writer path; no shared write connection across threads.
5. HTTP: loopback-only server on `127.0.0.1:6262`; no second server.
6. Rust/Go rewrite rejected for this phase; not foreclosed forever.

### Consequences

- The Phase 1 scaffold remains Python 3.9-compatible until Phase 2 raises the
  floor to 3.11.
- Concurrency is controlled by a single writer and bounded workers, not by locks
  scattered through the domain.
- `POWER_OFF` must cancel every task and close every public socket.
- Third-party dependencies are limited to public market-data transport; the
  application core stays stdlib.

---

## ADR-002 — TELEMETRY: SSE VS WEBSOCKETS

**Status:** Accepted for Phase 2  
**Date:** 2026-11-19  
**Supersedes:** none

### Context

The local dashboard needs state, position, risk, funding and ledger updates. It
must show `POWER_OFF` without keeping a background stream or polling loop alive.

### Decision

1. **`POWER_OFF`:** on-demand `GET /api/snapshot` only. No SSE, no WebSocket, no
   polling, no keep-alive timer.
2. **`POWER_ON` / `AUTOTRADER_RUNNING`:** Server-Sent Events for one-way
   server-to-browser updates.
3. Browser actions remain ordinary `POST` requests.
4. WebSockets are rejected for the UI; bidirectional complexity is not needed.
5. The stream is closed before `POWER_OFF` or `TAKE_BREAK`.

### Consequences

- `POWER_OFF` satisfies the zero-socket, zero-thread rule.
- A dropped SSE connection is recoverable by reconnect; it never becomes trading
  authority.
- The dashboard must not use `setInterval` polling as a fallback.

---

## ADR-003 — DELTA EXCHANGE INDIA PUBLIC GATEWAY AND 24/7 SESSIONS

**Status:** Accepted  
**Date:** 2026-11-19  
**Supersedes:** the prior instrument-master ADR (legacy venue)

### Context

Sandwich is pivoting exclusively to crypto derivatives on Delta Exchange India.
The venue is continuous, has public REST and WebSocket surfaces, and exposes
contracts whose strike width, lot, tick, multiplier, settlement currency and
expiry are metadata, not constants.

### Decision

1. **Venue:** Delta Exchange India.
2. **Public REST:** `https://api.india.delta.exchange`.
3. **Public WebSocket:** `wss://socket.india.delta.exchange`.
4. **Allowed data:** L2 book, public trades, mark price, index price, open
   interest, funding rates, instrument specifications, public candles.
5. **Forbidden:** every private execution endpoint, order submission,
   modification or cancellation, deposit/withdrawal API, and any API key or secret
   with trading or transfer privilege.
6. **Universe:** BTC and ETH options; BTC/ETH perpetual futures only as reference
   or synthetic delta hedge.
7. **Sessions:** continuous 24/7. Synthetic accounting epoch at 00:00 UTC; option
   settlement at 08:00 UTC per expiry cycle; funding at 00:00, 08:00 and 16:00
   UTC. No daily market close, no forced daily liquidation, no blanket overnight
   ban.
8. **Instrument cache:** validated from public metadata, swapped atomically, with
   last-known-good fallback. No mid-trade metadata mutation.
9. A stale, fragmented or out-of-order feed is a data-quality event; a bar is
   never fabricated.

### Consequences

- The old daily session model and its entry/liquidation times are gone.
- Open option positions must settle at expiry; perpetual positions accrue funding.
- Multi-day holds are legitimate.
- The gateway cannot mint, sign or send a private request.
- Legacy venue identifiers are removed by the CI scrub.

---

## ADR-004 — CRYPTO FEE, TAX AND FUNDING ENGINE

**Status:** Accepted  
**Date:** 2026-11-19  
**Supersedes:** the prior statutory-cost ADR (legacy venue)

### Context

Delta India charges maker/taker fees on options and perpetual futures. Indian
crypto taxation adds GST on fees, TDS under Section 194S where applicable, and a
30% VDA reporting regime. Perpetual funding is an economic cash flow, not a fee.
Slippage must reflect crypto L2 depth.

### Decision

1. Permanent friction identity:

   ```text
   friction = exchange_fee + GST + TDS
   net_pnl = gross_pnl - friction - funding
   ```

2. Exchange fees are versioned Delta maker/taker parameters, not hard-coded.
3. GST is 18% of applicable exchange/brokerage fees.
4. TDS is 1% where applicable; derivative scope and base are versioned.
5. The 30% VDA rate is a reporting provision on gross positive paper P&L, not a
   silent deduction from net trading P&L.
6. Funding is accrued at 00:00, 08:00 and 16:00 UTC:
   `funding = round(notional × funding_rate_e8 / 10^8)`, signed by side.
7. Slippage is applied once in the fill:
   `max(half_spread, depth_impact, mark_floor)` in the settlement atomic unit.
8. All money is fixed-point integer; each component is rounded `ROUND_HALF_UP` to
   the settlement unit and stored with `cost_model_version`.
9. No legacy statutory schedule is carried.

### Consequences

- Rate changes create a new version; old trades remain reproducible.
- Funding must be included in equity before risk checks.
- Slippage cannot be double-charged.
- The tax report and net P&L are separate outputs.

---

## ADR-005 — INDEPENDENT IDENTITY AND PORT 6262

**Status:** Accepted (foundational)  
**Date:** 2026-11-19  
**Supersedes:** none

### Context

Sandwich is an independent local application with its own repository, history and
runtime identity. The predecessor's source name is deliberately not reproduced in
tracked files.

### Decision

1. Independent repository and fresh root commit.
2. Identity: `Sandwich` in prose, `sandwich` in paths, `SANDWICH` in constants.
3. Fixed address: `127.0.0.1:6262`.
4. `APP_PORT` must equal `6262`; any other value is refused.
5. A busy port is a hard exit; no fallback or second instance.
6. No inherited data, databases or commit history.

### Consequences

- All links, callbacks, health probes and smoke tests use 6262.
- Identity and legacy-venue residue fail CI.
- The application never silently moves ports.

---

## ADR-006 — INTEGER-ONLY MULTI-ASSET STORAGE

**Status:** Accepted (foundational)  
**Date:** 2026-11-19  
**Supersedes:** prior single-currency integer decision

### Context

Sandwich now handles INR-settled and USDT-settled contracts, plus BTC base
quantity. Binary floating point cannot represent these values exactly.

### Decision

1. INR money: integer `*_paise` at 1/100.
2. USDT money: integer `*_micro_usdt` at 1/1,000,000.
3. BTC base quantity: integer `*_satoshi` at 1/100,000,000.
4. Funding rates: integer `funding_rate_e8` at 1/100,000,000.
5. No `REAL` column; no floating-point money in application state.
6. A row declares one settlement currency; mixed-scale columns are rejected.
7. In-memory arithmetic uses fixed-point decimal, `ROUND_HALF_UP`.
8. Conversions are recorded explicitly at the settlement mark.

### Consequences

- Schema and boot verification fail on a wrong-scale financial column.
- Every fee, funding and P&L component declares its rounding.
- Cross-currency comparisons require an explicit conversion row.

---

## ADR-007 — TERMINAL POSITION PREDICATE

**Status:** Accepted (foundational)  
**Date:** 2026-11-19  
**Supersedes:** none

### Context

A position that is not fully closed must never be treated as inert. Powering off,
restarting or entering break mode while it exists risks losing the exposure record.

### Decision

1. Universal predicate:

   ```sql
   status <> 'CLOSED'
   ```

2. Applies to every power guard, settlement check, break-disposition check and
   restart reconciler.
3. `POWER_OFF` is refused while the predicate matches.
4. The rule exists in application logic and in `trg_power_off_guard`.
5. `CLOSED` requires a close timestamp.
6. Future code reuses the predicate; it must not narrow it to `status = 'OPEN'`.

### Consequences

- Partially closed and manually controlled positions still block power-off.
- Expired but not settled options block power-off.
- Restart reconciliation must resolve or explicitly preserve them.

---

## ADR-008 — RESIDUAL CRYPTO PARAMETERS

**Status:** Open  
**Date:** 2026-11-19  
**Supersedes:** none

### Context

The crypto baseline resolves venue, instruments, 24/7 clocks, integer scales,
regimes, strategy contracts and risk ratios. Several venue-specific calibrations
cannot be frozen without exact Delta India data.

### Decision

The following remain `PENDING_REVIEW` and must not be defaulted in code:

| Item | Status |
|---|---|
| Exact Delta maker/taker rates, caps and effective dates | `PENDING_REVIEW` |
| TDS applicability and base for each derivative type | `PENDING_REVIEW` |
| Crypto L2 slippage-impact calibration | `PENDING_REVIEW` |
| Mark/index divergence calibration beyond 1.0% / 5 s | `PENDING_REVIEW` |
| Funding sign/rounding per contract | `PENDING_REVIEW` |
| BTC/ETH strike-width, lot, tick and multiplier defaults | `PENDING_REVIEW` |
| Multi-day hold and expiry-settlement edge cases | `PENDING_REVIEW` |
| `SIGKILL` mid-trade reconciliation | `PENDING_REVIEW` |
| Fragmented tick-packet handling | `PENDING_REVIEW` |
| 30% VDA reporting presentation | `PENDING_REVIEW` |
| `TAKE_BREAK` disposition persistence/UI | `PENDING_REVIEW` |

Everything else in the crypto baseline is frozen by the Constitution and this
register.

### Consequences

- Implementation may proceed on frozen areas.
- A pending item cannot be resolved by a code comment or a “reasonable default”.
- Each resolution updates `OPEN_QUESTIONS.md`, the affected specification, and
  the manifest pin.
