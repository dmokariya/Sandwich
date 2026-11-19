# SANDWICH — CONSTITUTIONAL ALIGNMENT AUDIT

> **Update 2026-11-19 (owner amendment 1.2.0 / ADR-012).** The R-multiple
> economic classifier (`WIN >= +0.35`, `SCRATCH [-0.10, +0.35)`, `LOSS < -0.10`)
> is authoritative. The net-P&L-sign rows in this historical audit are superseded
> by the addendum at the end of this document.

**Date:** 2026-11-19  
**Scope:** `dmokariya/Sandwich` only.  
**Authority:** `SANDWICH_CONSTITUTION.md` as amended on the same date.

This audit was completed before any corrective code was written. It records
every requirement from the operating specification, the behaviour that existed
at commit `94d8cf0`, and the correction applied.

---

## Compatibility matrix

| Constitutional requirement | Current behaviour (pre-correction) | Status | Required correction |
|---|---|---|---|
| Classification uses net realized P&L sign only | `scorecard.classify_outcome` used `R >= +0.35` / `R < -0.10` bands | **Conflict** | Classify on `net_pnl_micro_usdt > 0`, `< 0`, `== 0` |
| Exactly zero net P&L is SCRATCH | Scratch was the whole band `[-0.10R, +0.35R)` | **Conflict** | Scratch only when net P&L is exactly zero |
| R-multiple never classifies a trade | `R_i` was the classification variable | **Conflict** | Keep `R_i` as a nullable diagnostic column only |
| R-multiple may be missing without blocking learning | `record_trade` required positive `R_plan` | **Conflict** | Make `R_plan` optional; store `NULL` R when absent |
| Every 10th win adds exactly +10 | Implemented correctly | **Compliant** | Preserve |
| Every 10th loss subtracts exactly −5 | Implemented correctly | **Compliant** | Preserve |
| Scratch never moves counters or score | Implemented, but on the R band | **Conflict** | Preserve logic, correct the trigger |
| Negative score never eliminates a strategy | No culling; however Tier 3 was last in dispatch | **Compliant / Conflict** | Preserve no-culling; remove statistical dispatch precedence |
| Statistical metrics are observational only | `pipeline.bucket_priority` ranked strategies by score and LCB; `run_cycle` dispatched by Tier 1→2→3 | **Conflict** | Remove score/LCB from eligibility, ordering and dispatch |
| No statistical metric changes size, stops, risk, eligibility, survival | Sizing fixed at 1; but LCB/score changed dispatch order under the 50-trade ceiling | **Conflict** | Deterministic structural order; metrics report only |
| Learning runs on every closed parent trade | `scorecard.record_trade` had **no runtime caller** | **Missing** | Close path must update the bucket atomically |
| Bucket attribution uses the entry regime | `positions.metadata_json` did not store `regime_id` | **Missing** | Persist `regime_id` at entry and use it at close |
| Trade close + score event are one transaction | `settle_parent` and scorecard were separate transactions | **Missing** | Apply the score inside the settlement transaction |
| Duplicate trades cannot double-count | `score_events.trade_id UNIQUE`; duplicate parent rejected | **Compliant** | Preserve; add regression test |
| Net realized P&L includes all costs | Settlement used gross P&L − TDS; exit fee/GST were not charged; entry GST was not attributed | **Conflict** | Compute net = gross − entry fees − entry GST − exit fees − exit GST − TDS |
| Depth-aware paper execution | L2 VWAP, slippage floor and illiquidity step implemented | **Compliant** | Preserve |
| Trading size permanently one lot | Pipeline builds `quantity=1`; sizing test exists | **Compliant** | Preserve; add regression test |
| Sentinel has independent veto authority | Seven gates, fail-closed, append-only `risk_events` | **Compliant** | Preserve |
| Sentinel limits are not performance-adjusted | No code path adjusts limits from score/LCB/win rate | **Compliant** | Add regression test |
| Risk validation fails closed | `sentinel.evaluate` returns veto on any exception or missing input | **Compliant** | Preserve |
| Exactly 20 strategies | Registry count enforced and tested | **Compliant** | Preserve |
| Exactly 6 regimes | Six IDs enforced in schema and classifier | **Compliant** | Preserve |
| Exactly 120 independent buckets | 20 × 6 seeded; boot verifies `(120, 20, 6)` | **Compliant** | Preserve |
| Buckets never share counters or scores | One row per `(strategy, regime)`; atomic update by key | **Compliant** | Add cross-bucket independence test |
| No autonomous strategy elimination | No delete/cull path | **Compliant** | Preserve |
| No forced trades to hit 50 | Ceiling only, never a quota | **Compliant** | Preserve |
| Paper only, no live execution | Public read-only adapter; doctrine token scan passes | **Compliant** | Preserve; add regression test |
| No backtesting / optimization | No historical simulator in the codebase | **Compliant** | Preserve |
| At most 7 days of candles | 2,016-bar cap and horizon trigger | **Compliant** | Preserve |
| Persistent state across restarts | SQLite WAL + `FULL`; counters persisted | **Compliant** | Add restart test |
| Open positions block shutdown | Application rule + `trg_power_off_guard` | **Compliant** | Add regression test |
| Atomic state transitions | `BEGIN IMMEDIATE`, audit row in the same transaction | **Compliant** | Preserve |
| Decimal/integer money only | Integer atomic columns; `Decimal` in calculations; boot rejects `REAL` | **Compliant** | Preserve |
| Documentation matches executable behaviour | `LEARNING_ENGINE.md` and `RISK_MANAGEMENT.md` froze the R-band and tiering; no strategy/execution specifications existed | **Conflict / Missing** | Amend docs; create `STRATEGY_SPECIFICATION.md` and `EXECUTION_SPECIFICATION.md` |

---

## Violations found

1. **V-01 — R-multiple controlled trade classification.** The code and two
   frozen documents contradicted the Constitution's own Article VI §6.4
   ("Exact scratch: net realized P&L == 0").
2. **V-02 — Statistical metrics controlled dispatch.** Score and LCB assigned
   Tier 1/2/3, and dispatch order followed the tier. Under the daily ceiling
   and `MAX_PROPOSALS_PER_CYCLE`, that changed which strategies could trade.
3. **V-03 — The learning loop was not connected.** `scorecard.record_trade` was
   exercised only by tests; no settlement path updated a bucket.
4. **V-04 — Regime attribution was missing at close.** Positions carried
   `strategy_id` but not `regime_id`, so a close could not identify its bucket.
5. **V-05 — Net P&L was incomplete.** Exit fees and exit GST were never
   charged; entry GST was not attributable; the score had no net figure.
6. **V-06 — Documentation drift.** `LEARNING_ENGINE.md`, `RISK_MANAGEMENT.md`,
   `ARCHITECTURE.md`, `PROJECT_OVERVIEW.md` and `DECISIONS.md` described the
   superseded R-band and tiering rules.
7. **V-07 — Missing specifications.** `docs/STRATEGY_SPECIFICATION.md` and
   `docs/EXECUTION_SPECIFICATION.md` did not exist.

## Corrections applied

- `app/engine/scorecard.py`: sign-based classification, optional R diagnostic,
  transactional `apply_trade_locked` used by settlement.
- `app/engine/pipeline.py`: removed `bucket_priority`; deterministic eligible
  strategy order; no tier fields; `R_plan` carried for diagnostics only.
- `app/engine/matcher.py`: entry regime/R_plan/GST in metadata; full net
  settlement including exit fees and GST; atomic bucket update at close.
- `app/orchestrator.py`: uses structural eligibility; settlement inherits the
  new close path.
- Documentation amended and re-pinned; new strategy and execution
  specifications added.
- Regression tests added for every mandatory item in the specification.

## Deliberately unchanged

- The seven Sentinel gates and their frozen numeric thresholds.
- The +10 / −5 scoring arithmetic.
- The 50-trade ceiling (never a quota).
- The 2,016-bar horizon and 160-bar warm-up.
- The paper-only adapter and the read-only allowlist.

---

## Addendum — owner amendment 1.2.0 (ADR-012)

The owner subsequently ruled that the raw P&L sign is not the economic
classifier. The current rule is the post-cost R-multiple:

```text
WIN      R_i >= +0.35
SCRATCH  -0.10 <= R_i < +0.35
LOSS     R_i < -0.10
```

`R_i = net_realized_PnL / R_plan`, computed with exact Decimal arithmetic; a
missing or non-positive `R_plan` fails closed. The +10/−5 arithmetic, 120-bucket
isolation, no-retirement rule, observational statistics and atomic settlement
learning remain in force.

The owner also directed that the frozen twenty structural strategies be
activated by declarative technical triggers on one synchronized closed-bar
`MarketView`, and that warm-up hydration use public REST only. The current
authority is `SANDWICH_CONSTITUTION.md` 1.2.0, `LEARNING_ENGINE.md` 1.6.0,
`RISK_MANAGEMENT.md` 1.7.0, `STRATEGY_SPECIFICATION.md` 1.1.0 and
`EXECUTION_SPECIFICATION.md` 1.1.0.
