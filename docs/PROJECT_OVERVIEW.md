# SANDWICH — PROJECT OVERVIEW

**Document ID:** `DOC-SW-OVERVIEW-001`  
**Version:** `1.0.0-DRAFT`  
**Status:** `PLAN ONLY — PHASE 1 PAPERWORK`  
**Phase:** `0.1.0-INIT`

---

## 1. MISSION STATEMENT

Sandwich is a local paper-simulation environment built to make disciplined,
auditable decisions without any possibility of live order routing.

Its first obligation is governance: explicit laws, a fixed runtime boundary, a
terminal-state predicate that cannot be bypassed, and an honest register of what
is not yet specified. The quantitative domain is deliberately empty.

> All trading strategies, financial cost schedules and mathematical scoring
> engines are **PENDING OWNER SPECIFICATION & ARCHITECTURAL FREEZE**.
> No formula, threshold, fee rate or regime rule may be invented in this phase.

---

## 2. SCOPE

### In scope for Phase 1

- Foundational governance documents and their byte-identical mirrors.
- Constitutional laws covering paper isolation, no overfitting, lookback cap,
  risk priority, engine independence and invariant protection.
- Architecture, state-machine specification and decision register.
- Explicit open questions blocking quantitative work.
- The existing local runtime frame: port 6262, SQLite persistence, PowerGate
  states and verified backups.

### Out of scope for Phase 1

- Any strategy, indicator, regime classifier or scoring engine.
- Any broker/exchange integration, order model or fill simulator.
- Any fee, tax or commission schedule.
- Any live execution or external order-submission path.
- Any backtest, forward test, walk-forward or historical optimisation module.

---

## 3. OPERATIONAL RUNTIME

| Item | Value |
|---|---|
| Address | `http://localhost:6262` |
| Bind | `127.0.0.1:6262` only |
| Port policy | `APP_PORT` must be `6262`; any other value is refused |
| Busy-port policy | Hard exit; never fall back to another port |
| Exposure | Loopback only; no public listener |
| Mode | `SCAFFOLD_ONLY` / paper simulation |
| Persistence | Local SQLite, WAL, `synchronous = FULL` |
| Currency | Integer `*_paise` only |
| Time | ISO-8601 UTC |

The dashboard is served from the same process. It has no automatic polling loop:
data is fetched on load and on explicit operator action.

---

## 4. RESOURCE FOOTPRINT

Sandwich is designed to be a quiet local process.

- **`POWER_OFF`:** no application-owned CPU. No worker threads, timers,
  pollers, schedulers or queue consumers. The process blocks on the listening
  socket; only kernel wakeups occur.
- **Request handling:** short-lived daemon threads, one per HTTP request, then
  released.
- **`POWER_ON`:** persistence is available; domain workers remain dead until
  separately specified and enabled.
- **`AUTOTRADER_RUNNING`:** the only state in which workers would be permitted;
  none exist in Phase 1.
- **`TAKE_BREAK`:** scanning paused; no worker accumulation.

The CI gate `T-DOC-10` scans `app/` for thread, timer, task and polling
constructs and fails the build if any appear.

---

## 5. PROCESS LIFECYCLE & POWERSTATION COMPATIBILITY

Sandwich is a foreground process managed by PowerStation. It does not
self-daemonize and does not spawn a second server.

| Event | Contract |
|---|---|
| Start | PowerStation launches `make run` / `python3 -m app.main` from the repository root |
| Startup checks | Settings, port 6262, protected hashes, SQLite schema |
| Ready signal | `listening: http://127.0.0.1:6262` on stdout |
| Health probe | `GET http://127.0.0.1:6262/api/health` |
| Stop request | `SIGTERM` (or `SIGINT`) |
| Shutdown | Stop accepting requests, mark `shutdown_clean = 1`, close SQLite, exit `0` |
| Config/integrity failure | Exit `1` before serving |
| Busy port | Exit `3`; no fallback, no second instance |
| Logs | Stdout/stderr; runtime evidence also recorded in SQLite |

PowerStation must treat exit `1` and `3` as failed starts and must not retry with
a different port.

---

## 6. OPERATING PRINCIPLES

1. **Governance before mathematics.** Rules and boundaries are frozen before any
   formula is written.
2. **Paper only.** No external order path exists by construction.
3. **Fail closed.** Integrity, port, risk or ambiguity failures stop the
   affected path rather than degrade silently.
4. **One source of truth.** Schema lives in one document; specifications live in
   root and are mirrored.
5. **Evidence over assertion.** State changes, risk verdicts and backups are
   recorded, hashed or verified.
6. **Explicit incompleteness.** Anything not yet decided is labelled
   `PENDING`, not guessed.

---

## 7. PHASE 1 DELIVERABLES

| Artifact | Purpose |
|---|---|
| `SANDWICH_CONSTITUTION.md` | Supreme laws and enforcement map |
| `PROJECT_OVERVIEW.md` | Mission, runtime, footprint, lifecycle |
| `ARCHITECTURE.md` | Topology, four-tier state machine, data standard |
| `DECISIONS.md` | ADR-001 to ADR-004 |
| `OPEN_QUESTIONS.md` | Owner determinations blocking quantitative work |

All five are mirrored under `docs/` and hash-pinned in
`protected.manifest.json`.

---

## 8. SUCCESS CRITERIA

Phase 1 is complete when:

- all five documents exist in root and `docs/` and are byte-identical;
- all five hashes are pinned;
- `make verify` passes every doctrine gate;
- `make test` passes;
- the repository contains no live order path, order-matching loop, backtest
  engine or unapproved trading formula;
- every unresolved quantitative parameter is recorded in `OPEN_QUESTIONS.md`.

---

## 9. WHAT SANDWICH IS NOT

Sandwich is not a trading bot, not a broker client, not a backtester, not an
investment-advice system and not a production execution platform. It is a
governed paper-decision environment whose quantitative content awaits an explicit
owner specification.
