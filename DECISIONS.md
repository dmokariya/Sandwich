# SANDWICH — DECISIONS

**Document ID:** `DOC-SW-DEC-001`  
**Version:** `1.0.0-DRAFT`  
**Status:** `PLAN ONLY — PHASE 1 REGISTER`  
**Phase:** `0.1.0-INIT`

Architectural Decision Records are append-only. A superseded decision is marked
`SUPERSEDED` and linked to its replacement; it is never rewritten away.

| ADR | Title | Status |
|---|---|---|
| ADR-001 | Independent identity and port binding (6262) | Accepted |
| ADR-002 | Integer-only financial storage | Accepted |
| ADR-003 | Terminal position predicate | Accepted |
| ADR-004 | Mathematics and strategy deferred status | Accepted |

---

## ADR-001 — INDEPENDENT IDENTITY AND PORT BINDING (PORT 6262)

**Status:** Accepted  
**Date:** 2026-11-19  
**Supersedes:** none

### Context

Sandwich is a clean extraction of the domain-agnostic harness proven in the
predecessor project. Carrying the old identity, port, data files or commit
history would create operator confusion, port contention and accidental
inheritance of domain behaviour that has not been approved here.

The predecessor's source identifier is deliberately not reproduced in this
repository: the identity-purge gate forbids legacy names in tracked files. The
extraction record survives here without reintroducing that identifier.

### Decision

1. Sandwich is an independent repository with a fresh root commit. No previous
   commit history, database, trade log or runtime artefact is carried over.
2. The application name is `Sandwich` in prose, `sandwich` in paths/packages and
   `SANDWICH` in constants.
3. The permanent local address is `127.0.0.1:6262`.
4. `APP_PORT` must equal `6262`. Any other value is a configuration error.
5. A busy port is a hard exit. There is no fallback port and no second instance.
6. Only the domain-agnostic patterns were retained: the SQLite harness, the
   PowerGate state machine, governance gates, secret redaction and the backup
   pipeline.
7. All strategies, broker integrations, instrument masters, statutory cost
   schedules and historical data were excluded.

### Consequences

- Dashboard links, OAuth-style callbacks (if ever added), health probes and smoke
  tests must all use 6262.
- Operators must stop a conflicting process rather than change the port.
- Every future service integration must treat 6262 as fixed.
- Identity residue is a release-blocking CI failure (`T-DOC-08`).

---

## ADR-002 — INTEGER-ONLY FINANCIAL STORAGE

**Status:** Accepted  
**Date:** 2026-11-19  
**Supersedes:** none

### Context

Binary floating-point cannot represent decimal money exactly. Accumulated
rounding error in balances, margins, fees and P&L is unacceptable in a simulated
environment that is meant to be audited.

### Decision

1. Every monetary value is stored as an integer in an atomic unit.
2. Column names end in `_paise` (the project's atomic unit).
3. SQLite affinity must be `INTEGER` for those columns.
4. `REAL` is prohibited for monetary data. The schema contract rejects any
   `REAL` column at all.
5. Application code must not use floating-point arithmetic for money.
6. Display formatting may convert integers to decimal text at the presentation
   boundary only.

### Consequences

- The schema verifier and doctrine tests fail if a financial column is not
  integer `*_paise`.
- Adapters and future fee models must define their rounding direction explicitly;
  rounding policy remains **PENDING OWNER SPECIFICATION**.
- Percentages and ratios may use floating point only when they are not money and
  never feed a monetary column without an explicit integer conversion rule.

---

## ADR-003 — TERMINAL POSITION PREDICATE

**Status:** Accepted  
**Date:** 2026-11-19  
**Supersedes:** none

### Context

A position that is not fully closed must never be treated as inert. Powering off,
restarting or entering break mode while such a position exists risks losing the
only record of an open exposure and breaks reconciliation.

### Decision

The universal terminal predicate is:

```sql
status <> 'CLOSED'
```

It must be applied in every power guard, square-off routine, break-disposition
check and restart reconciler.

Additional rules:

1. `POWER_OFF` is refused while the predicate matches any row.
2. The rule exists in application logic and in the SQLite trigger
   `trg_power_off_guard`; neither copy may be weakened.
3. A position is `CLOSED` only when `closed_at` is set.
4. Status transitions are guarded; arbitrary status rewrites are rejected.
5. Future square-off and reconciliation code must reuse the predicate rather
   than re-implement a narrower check such as `status = 'OPEN'`.

### Consequences

- A partially closed or manually controlled position still blocks power-off.
- Restart reconciliation must resolve or explicitly preserve terminal positions.
- The check must be tested at both the application and database layers.
- Power-guard implementation is active; square-off and restart-reconciler
  consumers remain **PENDING IMPLEMENTATION** with the domain layer.

---

## ADR-004 — MATHEMATICS AND STRATEGY DEFERRED STATUS

**Status:** Accepted  
**Date:** 2026-11-19  
**Supersedes:** none

### Context

No approved specification exists for the asset universe, session model, costs,
regimes, scoring or strategy behaviour. Writing code against assumptions would
create unapproved formulas and make later governance meaningless.

### Decision

The following are held at `PENDING_REVIEW` and may not be implemented, seeded,
hard-coded or inferred:

| Area | Status |
|---|---|
| Asset class and data source | `PENDING_REVIEW` |
| Session boundaries and cadence | `PENDING_REVIEW` |
| Strategy catalogue and entry/exit rules | `PENDING_REVIEW` |
| Market regime classification | `PENDING_REVIEW` |
| Scoring, learning and reward mechanics | `PENDING_REVIEW` |
| Reward-to-risk, sizing and quota formulas | `PENDING_REVIEW` |
| Statutory costs, commissions and fee schedules | `PENDING_REVIEW` |
| Risk limits and veto thresholds | `PENDING_REVIEW` |

The umbrella label in specifications is:

```text
PENDING OWNER SPECIFICATION & ARCHITECTURAL FREEZE
```

### Gate to implementation

A deferred area may move forward only when:

1. the owner records a determination in `OPEN_QUESTIONS.md`;
2. a specification is written, reviewed and frozen;
3. its document hash is pinned;
4. affected tests are added before implementation.

### Consequences

- No trading logic may be merged during Phase 1.
- Placeholder constants, "reasonable defaults", sample thresholds and illustrative
  formulas are prohibited.
- The forbidden-capability and domain-purge gates remain active.
- This ADR is superseded only by an explicit owner decision, not by code drift.
