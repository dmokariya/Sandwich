# SANDWICH — DECISIONS

**Document ID:** `DOC-SW-DEC-001`  
**Version:** `2.0.0-DRAFT`  
**Status:** `OWNER BASELINE — PENDING RATIFICATION`  
**Phase:** `0.1.1-INIT`

Architectural Decision Records are append-only. A superseded decision is marked
`SUPERSEDED` and linked to its replacement; it is never rewritten away.

| ADR | Title | Status |
|---|---|---|
| ADR-001 | Language runtime and concurrency model | Accepted (Phase 2) |
| ADR-002 | Telemetry: SSE vs WebSockets | Accepted (Phase 2) |
| ADR-003 | Instrument-master synchronization | Accepted (Phase 2) |
| ADR-004 | Indian statutory cost computation | Accepted (Phase 2) |
| ADR-005 | Independent identity and port 6262 | Accepted (foundational) |
| ADR-006 | Integer-only financial storage | Accepted (foundational) |
| ADR-007 | Terminal position predicate | Accepted (foundational) |
| ADR-008 | Residual quantitative discretion | Open |

---

## ADR-001 — LANGUAGE RUNTIME AND CONCURRENCY MODEL

**Status:** Accepted for Phase 2  
**Date:** 2026-11-19  
**Supersedes:** none

### Context

Sandwich must ingest read-only ticks and 5-minute bars, classify six regimes,
evaluate twenty strategies, authorize every candidate through an out-of-band risk
sentinel, and write multi-leg paper trades atomically to SQLite. The process is a
single local daemon; it must be near-zero CPU in `POWER_OFF` and recover cleanly
from restart.

Candidate runtimes were Python with `asyncio`, a Rust daemon, and a Go daemon.

### Decision

1. Runtime: **Python 3.11+**, standard library first.
2. Network I/O: a single `asyncio` event loop for read-only tick ingestion,
   reconnects and session timers.
3. Evaluation: one bounded worker task for regime and strategy computation; no
   unbounded thread creation.
4. Persistence: one SQLite writer path. Connections are never shared for
   concurrent writes across threads.
5. HTTP: loopback-only server on `127.0.0.1:6262`; no second server, no bundled
   web framework requirement.
6. Rust/Go rewrite: rejected for this phase on delivery speed and SQLite
   simplicity; not foreclosed forever.

### Consequences

- The current scaffold remains Python 3.9-compatible until Phase 2 raises the
  floor to 3.11.
- Concurrency bugs are prevented by a single writer and bounded workers rather
  than by locks scattered through the domain.
- `POWER_OFF` must cancel every task and close every reconnect loop; no task may
  survive the transition.
- Third-party dependencies are limited to read-only market-data transport; the
  application core stays stdlib.

---

## ADR-002 — TELEMETRY: SSE VS WEBSOCKETS

**Status:** Accepted for Phase 2  
**Date:** 2026-11-19  
**Supersedes:** none

### Context

The local dashboard needs state, position, risk and ledger updates. It must show
`POWER_OFF` without keeping a background stream or polling loop alive, because
`POWER_OFF` must remain zero-CPU with zero background workers.

Options were Server-Sent Events (SSE), WebSockets, and on-demand fetch only.

### Decision

1. **`POWER_OFF`:** on-demand `GET /api/snapshot` only. No SSE connection, no
   WebSocket, no client polling, no keep-alive timer.
2. **`POWER_ON` and `AUTOTRADER_RUNNING`:** Server-Sent Events for one-way
   server-to-browser updates. The browser reconnects automatically.
3. Browser-to-server actions remain ordinary `POST` requests.
4. WebSockets are rejected for the UI: they add bidirectional complexity that the
   control surface does not need.
5. The stream is closed before entering `POWER_OFF` or `TAKE_BREAK`.

### Consequences

- `POWER_OFF` satisfies the zero-thread rule; the dashboard still works.
- SSE is simpler than WebSockets and works over the existing loopback HTTP path.
- A dropped SSE connection is recoverable by reconnect; it never becomes a source
  of trading authority.
- The dashboard must not implement `setInterval` polling as a fallback.

---

## ADR-003 — INSTRUMENT-MASTER SYNCHRONIZATION

**Status:** Accepted for Phase 2  
**Date:** 2026-11-19  
**Supersedes:** none

### Context

Index option contracts, expiries and strike listings change daily. Sandwich needs
a correct local instrument cache before 09:15 IST, and must not mutate the cache
while trades are live.

### Decision

1. **08:30–09:00 IST:** fetch the read-only NSE instrument dump through Kite.
2. Validate completeness: required underlyings, unexpired contracts, valid lot
   sizes, strike steps and unique instrument tokens.
3. Build the new cache in a staging table; swap atomically only after validation.
4. On failure, retain the last-known-good cache, mark it `STALE`, and block new
   entries requiring missing contracts. Never fall back to a partial dump.
5. Cache TTL is one trading session. No mid-session refresh.
6. Record `synced_at`, source, row counts and validation verdict in the audit log.
7. No strategy may hard-code a strike, token, expiry or lot size.

### Consequences

- A failed 08:30 sync degrades safely: read-only visibility, no entries on
  unresolved contracts.
- Instrument changes are a daily, atomic event, not an in-trade mutation.
- The cache is a derived read-only artefact; it is never a source of truth for
  historical prices.

---

## ADR-004 — INDIAN STATUTORY COST COMPUTATION

**Status:** Accepted for Phase 2  
**Date:** 2026-11-19  
**Supersedes:** none

### Context

Paper P&L is meaningless without an explicit, auditable cost model. Rates change
by regulation; the formula must not. Slippage must be applied exactly once.

### Decision

1. Permanent formula:

   ```text
   friction = brokerage + STT + exchange + SEBI + stamp + GST
   net_pnl_paise = gross_pnl_paise - friction_paise
   ```

2. Current baseline rates:

   | Component | Baseline |
   |---|---|
   | Brokerage | 2,000 paise per executed leg |
   | STT (options premium, sell side) | 0.0010 |
   | Exchange fee (NSE premium turnover) | 0.0003503 |
   | SEBI turnover fee | 0.000001 |
   | Stamp duty (buy side) | 0.00003 |
   | GST | 0.18 × (brokerage + exchange + SEBI) |

3. All components use fixed-point decimal, `ROUND_HALF_UP` to whole paise, then
   sum.
4. Slippage is applied once inside the fill:
   `max(ceil(0.25 × spread_paise), ceil(0.0020 × ltp_paise))`. It is never a
   friction line.
5. Rates live in a versioned `fee_schedule`; `cost_model_version` is stored on
   every order, position and trade.
6. A regulatory change creates a new version; it never edits an old row.
7. No floating-point currency calculation is permitted.

### Consequences

- Cost changes are auditable by version.
- Slippage cannot be double-charged.
- Historical P&L remains reproducible against the version that produced it.
- The exact effective date of a rate change is an operational deployment fact,
  not a code edit.

---

## ADR-005 — INDEPENDENT IDENTITY AND PORT 6262

**Status:** Accepted (foundational)  
**Date:** 2026-11-19  
**Supersedes:** none

### Context

Sandwich is a clean extraction of the domain-agnostic harness proven in the
predecessor project. Carrying the old identity, port, data or commit history would
create operator confusion and accidental inheritance of unapproved behaviour.

The predecessor's source identifier is deliberately not reproduced in tracked
files; the identity-purge gate forbids legacy names.

### Decision

1. Independent repository, fresh root commit, no inherited data or history.
2. Identity: `Sandwich` in prose, `sandwich` in paths, `SANDWICH` in constants.
3. Fixed local address: `127.0.0.1:6262`.
4. `APP_PORT` must equal `6262`; any other value is refused.
5. A busy port is a hard exit; no fallback and no second instance.
6. Only domain-agnostic patterns were retained: SQLite harness, PowerGate,
   governance gates, redaction and backup pipeline.

### Consequences

- All links, callbacks, health probes and smoke tests use 6262.
- Identity residue and legacy-port residue fail CI.
- The application never silently moves to another port.

---

## ADR-006 — INTEGER-ONLY FINANCIAL STORAGE

**Status:** Accepted (foundational)  
**Date:** 2026-11-19  
**Supersedes:** none

### Context

Binary floating point cannot represent decimal money exactly. Accumulated error in
balances, margins, fees and P&L is unacceptable in an audited simulation.

### Decision

1. Money is an integer atomic unit in columns named `*_paise`.
2. SQLite affinity is `INTEGER`; `REAL` columns are prohibited.
3. In-memory money uses fixed-point decimal quantised to paise with
   `ROUND_HALF_UP`.
4. Display formatting converts to decimal text only at the presentation boundary.
5. Percentages and ratios may be floating point only when they are not money and
   never feed a monetary column without an explicit conversion rule.

### Consequences

- Schema and boot verification fail on a non-integer financial column.
- Every future cost, margin and P&L component must declare its rounding.
- Fee models are reproducible across platforms.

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

2. Applies to every power guard, square-off, break-disposition check and restart
   reconciler.
3. `POWER_OFF` is refused while the predicate matches.
4. The rule exists in application logic and in `trg_power_off_guard`; neither may
   be weakened.
5. `CLOSED` requires a close timestamp.
6. Future code reuses the predicate; it must not narrow it to `status = 'OPEN'`.

### Consequences

- Partially closed and manually controlled positions still block power-off.
- Restart reconciliation must resolve or explicitly preserve them.
- Application and database tests cover both layers.

---

## ADR-008 — RESIDUAL QUANTITATIVE DISCRETION

**Status:** Open  
**Date:** 2026-11-19  
**Supersedes:** ADR-004 of the Phase 1 register (deferred mathematics), in part

### Context

The owner baseline resolves venue, session, cadence, costs, the twenty strategy
contracts, the six-regime waterfall, scoring and risk limits. A small set of
micro-parameters and recovery behaviours remains genuinely undefined.

### Decision

The following remain `PENDING_REVIEW` and must not be defaulted in code:

| Item | Status |
|---|---|
| FINNIFTY strike width, lot size and tick conventions | `PENDING_REVIEW` |
| Exact definition of “tick surge baseline” for STRAT-20 | `PENDING_REVIEW` |
| Exact swing-high/low and reversal-candle definitions where prose remains | `PENDING_REVIEW` |
| Dynamic slippage under severe liquidity contraction | `PENDING_REVIEW` |
| `SIGKILL` mid-trade reconciliation | `PENDING_REVIEW` |
| Fragmented tick-packet handling | `PENDING_REVIEW` |
| `TAKE_BREAK` disposition modal persistence/UI | `PENDING_REVIEW` |

Everything else in the baseline is frozen by the Constitution and this register.

### Consequences

- Implementation may proceed only on frozen areas.
- A pending item cannot be resolved by a code comment or a “reasonable default”.
- Each resolution updates `OPEN_QUESTIONS.md`, then the affected specification,
  then the manifest pin.
