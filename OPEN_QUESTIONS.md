# SANDWICH — OPEN QUESTIONS

**Document ID:** `DOC-SW-OQ-001`  
**Version:** `1.0.0-DRAFT`  
**Status:** `OPEN — OWNER DETERMINATION REQUIRED`  
**Phase:** `0.1.0-INIT`

No answer below may be inferred, defaulted or coded by an agent. Each question
blocks a specific part of the quantitative architecture. Until it is resolved,
the affected area remains **PENDING OWNER SPECIFICATION & ARCHITECTURAL FREEZE**.

---

## Q1 — ASSET CLASS AND EXCHANGE / DATA API

**Question:** What specific asset class and exchange API will Sandwich connect
to?

**Owner determination:** `UNRESOLVED`

**Why it matters:** It fixes the instrument universe, tick/lot conventions, data
schema, session calendar and read-only ingestion contract.

**Blocks:** Ingestion Gateway, instrument master, market calendar, any strategy
specification.

**Constraints already fixed:** read-only data only; no order-submission path is
permitted by the Constitution.

---

## Q2 — SESSION BOUNDARIES

**Question:** What are the target session boundaries: fixed daily market hours or
24/7 continuous operation?

**Owner determination:** `UNRESOLVED`

**Why it matters:** It defines when evaluation may run, when the system must be
inactive, and how restarts reconcile across session edges.

**Blocks:** Scheduler, `POWER_ON` initialization, break-mode policy, daily reset
and calendar logic.

---

## Q3 — HUNTING CADENCE AND VOLUME

**Question:** What is the target daily trade volume or hunting cadence?

**Owner determination:** `UNRESOLVED`

**Why it matters:** It constrains candidate evaluation frequency, resource use,
paper-order throughput, audit volume and risk quotas.

**Blocks:** Evaluation loop design, worker policy, risk quota model, performance
budgets.

**Not permitted:** inventing a "reasonable" cadence to unblock coding.

---

## Q4 — STATUTORY COSTS AND FEES

**Question:** What statutory costs, commissions or exchange fees apply to this
specific asset universe?

**Owner determination:** `UNRESOLVED`

**Why it matters:** Paper P&L is only meaningful with an approved cost model.
Rates, slabs, minimums and rounding direction must be explicit.

**Blocks:** Fee engine, net P&L, ledger posting, break-even and any performance
claim.

**Constraints already fixed:** all amounts are integer `*_paise`; no floating
point money; rounding policy requires owner approval.

---

## Q5 — REGIME CLASSIFICATION MODEL

**Question:** What specific market regime classification model will govern
candidate selection?

**Owner determination:** `UNRESOLVED`

**Why it matters:** It defines the permitted inputs, lookback usage, state labels
and transition rules, and therefore which candidates may be evaluated in which
conditions.

**Blocks:** Regime classifier, candidate filtering, scoring inputs, audit schema.

**Constraints already fixed:** the 7-calendar-day lookback cap is inviolable and
no overfitting or historical optimisation is permitted.

---

## RESOLUTION PROTOCOL

For each question the owner records:

1. the determination;
2. the date and rationale;
3. the exact specification document affected;
4. whether the answer is frozen or provisional;
5. the hash re-pin if a frozen document changed.

An answer is not "resolved" because code already assumes it. Code follows the
recorded answer, never the reverse.

---

## BLOCKING RULE

While any question above is `UNRESOLVED`:

- no strategy, regime, cost, scoring or execution code may be written;
- no placeholder threshold, rate or formula may be committed;
- the runtime may continue to operate only as a governance scaffold in
  `POWER_OFF` / `POWER_ON` with no domain workers;
- `make verify` and `make test` must continue to pass.

---

## REGISTER

| ID | Topic | Status | Blocks |
|---|---|---|---|
| Q1 | Asset class and exchange/data API | `UNRESOLVED` | Ingestion, instruments, calendar |
| Q2 | Session boundaries | `UNRESOLVED` | Scheduler, daily lifecycle |
| Q3 | Hunting cadence and volume | `UNRESOLVED` | Evaluation loop, risk quotas |
| Q4 | Statutory costs and commissions | `UNRESOLVED` | Fee engine, net P&L |
| Q5 | Regime classification model | `UNRESOLVED` | Classifier, candidate filtering |
