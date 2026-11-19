# SANDWICH — ARCHITECTURE

**Document ID:** `DOC-SW-ARCH-001`  
**Version:** `1.0.0-DRAFT`  
**Status:** `PLAN ONLY — PHASE 1 BLUEPRINT`  
**Phase:** `0.1.0-INIT`

---

## 1. PURPOSE

This document fixes the system topology, the four-tier operational state machine
and the persistence standard for Sandwich. It separates what is already built
from what is explicitly deferred.

> All strategies, regime definitions, fee schedules, scoring mathematics and
> execution formulas are **PENDING OWNER SPECIFICATION & ARCHITECTURAL FREEZE**.
> Nothing in this document authorises a quantitative implementation.

---

## 2. HIGH-LEVEL TOPOLOGY

```text
                         Operator (localhost browser)
                                     │
                                     ▼
                         ┌───────────────────────┐
                         │  Web Server :6262     │
                         │  loopback only        │
                         └───────────┬───────────┘
                                     │
                                     ▼
                         ┌───────────────────────┐
                         │   State Sentinel      │
                         │  four-tier PowerGate  │
                         └───────────┬───────────┘
                                     │
                                     ▼
                         ┌───────────────────────┐
                         │  Persistent Database  │
                         │  SQLite WAL + FULL    │
                         └───────────┬───────────┘
                                     │
                                     ▼
                         ┌───────────────────────┐
                         │  Ingestion Gateway    │  PENDING
                         │  read-only data       │
                         └───────────┬───────────┘
                                     │
                                     ▼
                         ┌───────────────────────┐
                         │  Execution Engine     │  PENDING
                         │  paper simulation     │
                         └───────────────────────┘

         ┌──────────────────────────────────────────────┐
         │  Risk Sentinel (out-of-band)                 │
         │  unconditional veto over every signal,       │
         │  quota, schedule and learning recommendation │
         └──────────────────────────────────────────────┘
                       ─── veto ───► execution gate
```

### 2.1 Topology rules

1. The Web Server is the only listening surface and binds `127.0.0.1:6262`.
2. The State Sentinel is the sole authority for operational state.
3. Every state change and risk verdict is persisted before dependent action.
4. The Ingestion Gateway may read market data; it may never transmit an order.
5. The Execution Engine is a paper simulator. It has no broker write path.
6. The Risk Sentinel is out-of-band: strategy, scoring and scheduling code cannot
   invoke, edit or queue past its verdict.
7. Missing or indeterminate risk authorisation means **no new entries**.

---

## 3. FOUR-TIER STATE MACHINE

### 3.1 States

| State | Dashboard | Background work | Order generation |
|---|---|---|---|
| `POWER_OFF` | Read-only, except explicit `POWER_ON` | None | None |
| `POWER_ON` | Read/write controls | Database available; ingestion initialization only | Paused |
| `AUTOTRADER_RUNNING` | Read/write controls | Evaluation loop permitted (future) | Paper lifecycle active (future) |
| `TAKE_BREAK` | Mandatory disposition modal | Scanning paused | Paused |

### 3.2 `POWER_OFF`

- Dashboard is accessible in read-only mode. The only permitted mutation is the
  explicit `POWER_ON` command, which is itself audited.
- Application-owned CPU is `0.0` while idle: no worker thread, timer, poller,
  scheduler or queue consumer exists.
- All background workers are dead.
- The HTTP listener remains available so the dashboard and health endpoint can
  be read.

### 3.3 `POWER_ON`

- The database is hydrated and the schema contract is verified.
- Ingestion gateways may be initialized in read-only mode once specified.
- Order generation is paused.
- The autotrader is not running.

### 3.4 `AUTOTRADER_RUNNING`

- Opportunity evaluation and the paper order lifecycle may be active once the
  quantitative specification is frozen.
- This is the only state in which worker loops are permitted.
- Every candidate remains subject to the out-of-band risk veto.
- Phase 1 contains no evaluation or execution implementation.

### 3.5 `TAKE_BREAK`

Entering break mode requires an explicit disposition for every open position:

| Disposition | Meaning |
|---|---|
| `EXIT_NOW` | Square off the position through the paper engine |
| `CONTINUE_AUTO_MANAGEMENT` | Leave the position under declared automatic rules |
| `TRANSFER_TO_MANUAL` | Remove it from automatic decision-making |

- Scanning and new entries are paused.
- The dashboard presents a mandatory modal; it cannot be dismissed with an
  undisposed position.
- Dispositions are recorded append-only and audited.
- Break mode engages only when every open position has exactly one disposition.
- If there are no open positions the requirement is vacuously satisfied and the
  state may engage after an explicit confirmation.
- Leaving `TAKE_BREAK` returns to `POWER_ON`; resuming automatic trading is a
  separate, explicit transition to `AUTOTRADER_RUNNING`.

### 3.6 Transition matrix

| From | To | Precondition |
|---|---|---|
| `POWER_OFF` | `POWER_ON` | Explicit operator command |
| `POWER_ON` | `POWER_OFF` | Zero terminal positions |
| `POWER_ON` | `AUTOTRADER_RUNNING` | Explicit command; risk authority available |
| `POWER_ON` | `TAKE_BREAK` | Every open position dispositioned |
| `AUTOTRADER_RUNNING` | `POWER_ON` | Stop request |
| `AUTOTRADER_RUNNING` | `POWER_OFF` | Zero terminal positions |
| `AUTOTRADER_RUNNING` | `TAKE_BREAK` | Every open position dispositioned |
| `TAKE_BREAK` | `POWER_ON` | Modal completed |
| `TAKE_BREAK` | `POWER_OFF` | Zero terminal positions |

Any other edge is illegal. A transition to `POWER_OFF` is refused while any
position has `status <> 'CLOSED'`.

### 3.7 Terminal-position predicate

The predicate is universal:

```sql
status <> 'CLOSED'
```

It applies to the power guard, square-off logic, restart reconciliation and any
future break disposition. A position is terminal only when its status is exactly
`CLOSED` and its close timestamp is set.

---

## 4. PERSISTENCE STANDARD

| Concern | Standard |
|---|---|
| Engine | Local SQLite |
| Journal | `PRAGMA journal_mode = WAL` |
| Durability | `PRAGMA synchronous = FULL` |
| Foreign keys | `PRAGMA foreign_keys = ON` |
| Lock wait | `PRAGMA busy_timeout = 30000` |
| Currency | Integer atomic units in `*_paise` columns |
| Floating point money | Prohibited; no `REAL` columns |
| Time | ISO-8601 UTC (`YYYY-MM-DDTHH:MM:SS.mmmZ`) |
| DDL source | `DATABASE_SCHEMA.md` only |
| Migration | Generated; hand edits fail the build |

### 4.1 Database invariants

- A trigger blocks `POWER_OFF` while a non-`CLOSED` position exists.
- Audit and ledger tables reject `UPDATE` and `DELETE`.
- A position may be `CLOSED` only when `closed_at` is set.
- The schema is verified at boot; failure is a hard stop.
- Backups checkpoint the WAL before snapshotting and restore purges stale
  `-wal`/`-shm` files.

### 4.2 Schema scope

The Phase 1 schema is deliberately generic: `system_state`, `positions`,
`ledger_entries`, `constitutional_audit_log`, `system_logs` and `backups`.
Orders, fills, strategies, regimes, risk events and dispositions are future
tables and must not be invented before their specifications are frozen.

---

## 5. COMPONENT STATUS

| Component | Responsibility | Status |
|---|---|---|
| Web Server `:6262` | Loopback UI and JSON API | Implemented |
| State Sentinel | Four states, legal edges, audit, `POWER_OFF` guard | Implemented |
| `TAKE_BREAK` disposition modal | Mandatory per-position disposition | PENDING IMPLEMENTATION |
| Persistent Database | WAL/FULL, integer currency, triggers | Implemented |
| Protected-document integrity | SHA-256 pinning, fail-closed boot | Implemented |
| Credential redaction | Environment/token masking and secret scan | Implemented |
| Backup / restore / prune | Atomic checksummed archives | Implemented |
| Ingestion Gateway | Read-only market data | PENDING OWNER SPECIFICATION |
| Execution Engine | Paper order lifecycle and fills | PENDING OWNER SPECIFICATION |
| Risk Sentinel | Out-of-band veto authority | PENDING OWNER SPECIFICATION |
| Regime / scoring / learning | Mathematics and classification | PENDING OWNER SPECIFICATION |
| Strategy catalogue | Candidate generation | PENDING OWNER SPECIFICATION |
| Fee / statutory cost model | Cost accounting | PENDING OWNER SPECIFICATION |

**Phase 1 boundary:** the runtime scaffold implements the four state labels, legal
edges, audit trail, fixed port and `POWER_OFF` guard. It does not implement the
disposition modal, ingestion, execution, risk sentinel or any quantitative
engine. Those are specified here but remain unfrozen.

---

## 6. WEB SURFACE

| Method | Path | Purpose | Mutating |
|---|---|---|---|
| `GET` | `/` | Dashboard | No |
| `GET` | `/api/health` | Identity, port, integrity, state | No |
| `GET` | `/api/snapshot` | Full read-only snapshot | No |
| `POST` | `/api/state` | Request a state transition | Yes |

Rules:

- Loopback only; request bodies capped; JSON object required.
- Illegal transitions return `409`; malformed input returns `400`.
- The dashboard performs no automatic polling.
- State writes are serialized against the shared SQLite connection.
- A refused transition leaves state and audit unchanged.

---

## 7. RISK ARCHITECTURE (SPECIFIED, NOT IMPLEMENTED)

1. Risk is a separate authority, not a module inside strategy code.
2. It receives proposed intent and returns an immutable verdict.
3. Its veto overrides signal strength, quota, schedule and learning output.
4. A missing or failed verdict means fail closed.
5. Risk decisions are append-only and recorded before execution.
6. Scoring may report; it may not grant permission.

No risk formula, threshold or limit is defined in Phase 1. Those parameters are
blocked by `OPEN_QUESTIONS.md` and ADR-004.

---

## 8. GOVERNANCE AND OBSERVABILITY

- `protected.manifest.json` pins frozen documents; boot refuses drift.
- `make verify` checks hashes, mirrors, schema sync, identity scrub, domain purge,
  zero-CPU structure, port pin and secret leakage.
- `make test` runs unit, doctrine and integration suites.
- `constitutional_audit_log` records boot integrity and state transitions.
- `system_logs` is the operational log sink.
- Backups are atomic, checksummed and stored outside the repository.

---

## 9. EXPLICIT NON-GOALS

- No live order routing or exchange submission.
- No backtesting, forward testing or walk-forward optimisation.
- No historical curve-fitting or parameter search against outcomes.
- No strategy, regime, scoring or fee logic before owner freeze.
- No second listening port, public listener or bundled web framework.

---

## 10. PHASE GATES

| Gate | Required evidence |
|---|---|
| Phase 1 paperwork | Five documents mirrored and hash-pinned |
| Quantitative freeze | ADR-004 replaced by approved specifications |
| Ingestion approval | `OPEN_QUESTIONS.md` Q1/Q2/Q5 resolved |
| Cost model approval | `OPEN_QUESTIONS.md` Q4 resolved |
| Execution approval | Paper-only design review; no live path |
| Risk approval | Out-of-band veto design and append-only audit |
