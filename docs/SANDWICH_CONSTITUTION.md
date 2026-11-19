# SANDWICH — CONSTITUTION

**Document ID:** `DOC-SW-CONST-001`  
**Version:** `1.0.0-DRAFT`  
**Status:** `PLAN ONLY — PENDING OWNER RATIFICATION`  
**Phase:** `0.1.0-INIT — INITIAL PAPERWORK`

This document is the supreme law of Sandwich. On ratification it is frozen and
hash-pinned in `protected.manifest.json`. No application behaviour, strategy,
scoring mechanism or operational convenience may contradict it.

---

## PREAMBLE

Sandwich is a local, simulated paper environment. Its purpose is to evaluate
decisions without any possibility of routing a live order, and to do so under
governance that is explicit, auditable and resistant to silent modification.

The quantitative domain — strategies, regimes, fee schedules and scoring — is
deliberately **PENDING OWNER SPECIFICATION & ARCHITECTURAL FREEZE**. This
Constitution governs the frame, not the mathematics.

---

## ARTICLE 1 — PAPER SIMULATION ISOLATION

**1.1** Sandwich operates strictly as a simulated paper environment.

**1.2** No live order-routing path may exist. No exchange order-submission
endpoint, broker write credential, order-signing routine or network call capable
of transmitting an order may be present in the repository, including in disabled
or feature-flagged code.

**1.3** Market data may be ingested only in read-only form, and only after the
owner has approved the data source under `OPEN_QUESTIONS.md`.

**1.4** Any proposal to add live capability is a constitutional amendment, not a
feature patch. It must not be smuggled in through configuration.

**1.5** The build gate must fail if forbidden order-capability tokens or modules
appear. Paper fills, balances and P&L are simulated records only.

---

## ARTICLE 2 — ZERO HISTORICAL OVERFITTING

**2.1** Backtesting is prohibited.

**2.2** Forward testing, walk-forward optimisation, historical curve-fitting,
parameter sweeps against historical outcomes and any equivalent retrospective
tuning are prohibited.

**2.3** A module with those capabilities may not be merged even if it is disabled,
unregistered or reachable only by a hidden flag.

**2.4** Evaluation is forward-only on data admitted under Article 3. The system
may record outcomes for audit; it may not optimise against them.

**2.5** Historical archives, bulk candle stores and reconstruction pipelines
whose purpose is retrospective evaluation are out of scope.

---

## ARTICLE 3 — LOOKBACK HORIZON CAP

**3.1** The inviolable lookback boundary is:

```text
LOOKBACK_CAP_DAYS = 7 calendar days
```

measured backwards from the evaluation timestamp in UTC.

**3.2** Any historical candle, bar, chart series or derived indicator that
requires data older than the boundary must be rejected before it reaches an
indicator, regime, scoring or signal path.

**3.3** The cap is not an environment variable, strategy parameter, optimiser
input or runtime override. It may change only by constitutional amendment under
Article 6.

**3.4** If a requested window exceeds the cap, the correct behaviour is a clean
refusal and an audit record — never silent truncation, extrapolation or
substitution.

**3.5** Implementation status: `PENDING IMPLEMENTATION`. No historical ingestion
or indicator path exists in the Phase 1 scaffold. The cap is binding on every
future implementation.

---

## ARTICLE 4 — AIR-GAPPED RISK PRIORITY

**4.1** Risk authorization operates out-of-band from signal generation,
scheduling, scoring and learning.

**4.2** Risk authority possesses an unconditional veto over every trading
signal, entry quota, sizing proposal, schedule and learning recommendation.

**4.3** No application state — including `AUTOTRADER_RUNNING` — may override,
queue past or reinterpret a risk veto.

**4.4** A risk decision must be recorded append-only before any paper order
lifecycle step that depends on it.

**4.5** If the risk authority is unavailable, cannot be evaluated, or returns an
indeterminate result, the system fails closed: no new entries.

**4.6** Implementation status: `PENDING OWNER SPECIFICATION & ARCHITECTURAL
FREEZE`. The Phase 1 scaffold establishes only the persistence and state frame.

---

## ARTICLE 5 — MATHEMATICAL ENGINE INDEPENDENCE

**5.1** Scoring, regime classification and evaluation mathematics are strictly
separated from portfolio risk controls.

**5.2** No scoring component may read, mutate or bypass risk limits. No risk
component may require a score in order to grant permission.

**5.3** The only permitted coupling is a one-way interface:

```text
immutable score record  ->  audit / reporting
risk verdict (approve | veto)  ->  execution gate
```

**5.4** A change to either side must be reviewable without changing the other
side's contract.

**5.5** Implementation status: `PENDING OWNER SPECIFICATION & ARCHITECTURAL
FREEZE`. No score engine, regime model or risk sentinel exists in Phase 1.

---

## ARTICLE 6 — INVARIANT PROTECTION

**6.1** No developer, AI agent, sub-routine or operator may silently modify,
disable or bypass a constitutional rule.

**6.2** Frozen documents are pinned by SHA-256 in `protected.manifest.json`.
Boot fails closed on a missing file or hash drift.

**6.3** A change to a frozen document requires an explicit owner amendment, a
recorded rationale, `make pin`, and a passing `make verify` and `make test`.

**6.4** Root specifications and their `docs/` mirrors must remain
byte-identical. Mirror drift is a release-blocking defect.

**6.5** The runtime binds only `127.0.0.1:6262`. Any other `APP_PORT` is refused;
a busy port is a hard exit, never a fallback.

**6.6** Persistence invariants are protected in code and in SQLite:

- WAL journal mode and `synchronous = FULL`;
- integer-only currency in `*_paise` columns, with no floating-point money;
- ISO-8601 UTC timestamps;
- the terminal-position predicate `status <> 'CLOSED'` for every power guard,
  square-off and restart reconciler;
- append-only audit and ledger tables.

**6.7** Any attempt to bypass an invariant is a constitutional violation. The
correct response is to halt the affected path, preserve evidence, and require an
owner decision.

---

## SCHEDULE A — DEFINITIONS

| Term | Meaning |
|---|---|
| Paper simulation | Local records of hypothetical orders, positions and P&L; no external order transmission. |
| Lookback cap | Maximum age of historical data admitted to evaluation (7 calendar days). |
| Terminal position | Any position whose `status` is not `CLOSED`. |
| Out-of-band risk | A risk authority whose decision path is independent of strategy, scoring and scheduling code. |
| Frozen document | A specification whose SHA-256 is pinned in `protected.manifest.json`. |
| Owner amendment | A recorded, explicit decision by the project owner to change a frozen rule. |

---

## SCHEDULE B — ENFORCEMENT MAP

| Rule | Primary enforcement | Status |
|---|---|---|
| Art. 1 — paper isolation | Forbidden-capability scan; code review | Scaffold scan active |
| Art. 2 — no overfitting | Forbidden-token scan; architecture review | Active |
| Art. 3 — lookback cap | Future ingestion guard + doctrine tests | PENDING IMPLEMENTATION |
| Art. 4 — risk veto | Future out-of-band sentinel + append-only audit | PENDING DESIGN |
| Art. 5 — engine independence | Future module boundaries + contract tests | PENDING DESIGN |
| Art. 6 — invariants | Manifest hashes, CI gates, SQLite triggers, fixed port | Active |

---

## SCHEDULE C — PENDING REGISTER

The following remain **PENDING OWNER SPECIFICATION & ARCHITECTURAL FREEZE** and
must not be invented ahead of the owner's determination:

- asset class and exchange/data API;
- session boundaries and hunting cadence;
- statutory costs, commissions and fee schedules;
- regime classification model;
- scoring and learning mathematics;
- reward-to-risk, sizing and quota formulas;
- any strategy catalogue;
- live-capability questions are not pending: they are prohibited by Article 1.

---

## RATIFICATION

This draft becomes `1.0.0` only when the owner ratifies it, the five Phase 1
documents are mirrored byte-identically, and `protected.manifest.json` is
re-pinned. Until then every quantitative section remains explicitly unfrozen and
no trading code may be written against it.
