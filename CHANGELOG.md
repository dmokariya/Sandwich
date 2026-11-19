# SANDWICH — CHANGELOG

All notable changes are recorded here. Dates are UTC.

---

## 2026-11-19 — ATM STRIKE-WIDTH RESOLUTION FIX

### Fixed

- `app/engine/pipeline.py`: the structural resolver derived `W` from the
  smallest adjacent strike gap anywhere on the expiry ladder. Venue ladders
  widen in the wings and insert half-step strikes, so on BTC the money ladder
  is 200 USDT while the tail contains 100-USDT gaps; `W` collapsed to 100 and
  every leg with a non-zero offset targeted an unlisted strike. Fourteen of the
  twenty contracts could never resolve on the primary underlying. `W` is now
  the modal adjacent gap in the window centred on ATM (`atm_strike_width`).
  No strategy, trigger, sizing, Sentinel or ceiling logic changed.
- `tests/unit/test_pipeline.py`: cover the non-uniform ladder directly (the
  helper returns the money step, and an offset leg resolves at ATM+1W).

### Changed

- `app/orchestrator.py`: `telemetry_snapshot()` no longer falls back to the
  most recent `CLASSIFIED` history row when the live regime is G7. The status
  bar now reports the genuine live classification (or nothing) instead of a
  stale regime id while the regime panel correctly shows `INSUFFICIENT_DATA`.
- `tests/unit/test_orchestrator.py`: assert telemetry reports `None` when the
  live evaluation is `INSUFFICIENT_DATA`, even with classified history present.

---

## 2026-11-19 — OPERATIONAL TELEMETRY BAR AND TOAST ALERTS

### Added

- `app/static/app.js` + `app/static/style.css`: a native toast stack for
  hydration, regime, trigger, veto, paper-entry, settlement and experience
  events, plus a fixed 28px monospace status bar (engine, public feed, ring,
  scanner, portfolio caps, I/O diode). No framework, CDN or client polling.
- `app/web.py`: `Context.telemetry()` and read-only
  `GET /api/telemetry/status`, and a `telemetry` block on the dashboard/SSE
  payload. The fallback path reads only `system_state`, `account_balances`,
  `positions` and `orders`; it never writes or fabricates a tick.
- `app/orchestrator.py`: an in-memory, bounded event log and observational
  counters (pulse, genuine ticker latency, I/O sequence, scan window, signed
  net vega). Events are emitted only from real hydration, regime, pipeline,
  settlement and scorecard results.
- `app/engine/pipeline.py`: `PipelineRunResult` now carries read-only
  `triggered_candidates` and `executed_trades` detail for telemetry. Eligibility,
  ordering, Sentinel gating and dispatch are unchanged.
- `app/engine/matcher.py`: `CloseResult` now carries the exact `r_multiple` and
  `score_delta` already computed by the scorecard.

### Changed

- Money in the status bar and toasts is formatted from integer micro-USDT with
  exact `Decimal`/string arithmetic; no floating-point monetary display.
- The active-position segment reads `SentinelConfig.max_positions` (currently
  8) rather than a hardcoded 5, so the bar cannot contradict frozen Gate 5.
- The pinned UI assets (`app/static/app.js`, `app/static/style.css`,
  `app/templates/index.html`) were amended by owner request and re-pinned.

### Tests

- Read-only telemetry endpoint, exact micro-USDT formatting and asset/CSP
  checks.
- Hydration success/failure toasts, live feed counters, ring/warm-up state,
  pipeline trigger/veto/entry messages and settlement formatting.

---

## 2026-11-19 — OPERATIONAL CLOSURE: BOOT SEED, L2 FALLBACK, PER-UNDERLYING VIEWS

### Changed

- `app/main.py`: `create_app` calls `bootstrap.ensure_account(conn)` at boot,
  so the 10,000 USDT paper balance exists before any worker or candidate.
- `app/engine/pipeline.py`: each underlying now resolves against its own
  `MarketView`; a missing L2 book falls back to a one-level ticker best bid/ask
  book, with the matcher applying the normal illiquidity penalty beyond it.
- `app/domain/sentinel.py`: Gate 4 uses `normalize_delta(delta, quantity,
  contract_multiplier_e8)`, i.e. `delta × quantity × contract_multiplier` in
  underlying units. The Gate 7 vega cap stays frozen at 5 USDT/vol point.
- `app/orchestrator.py`: maintains independent views for BTC and ETH; hydration
  fills the ring to the 2,016-bar cap and reloads only five-minute-aligned rows;
  sub-minute candles are rejected.
- `RISK_MANAGEMENT.md` and `EXECUTION_SPECIFICATION.md` updated to match.

### Tests

- Boot seeds the paper account.
- Per-underlying view selection and ticker-quote fallback.
- Gate 4 delta normalization across BTC and ETH multipliers.
- Non-five-minute candle rejection and 168-hour hydration.

---

## 2026-11-19 — SIGNAL ENGINE INTEGRATION AND R-MULTIPLE LOCK

### Changed

- `app/engine/scorecard.py`: outcome classification restored to the post-cost
  R-multiple under owner amendment 1.2.0 — WIN `R >= +0.35`, SCRATCH
  `[-0.10, +0.35)`, LOSS `R < -0.10`, exact Decimal arithmetic, missing
  `R_plan` fails closed. The +10/−5 and 120-bucket rules are unchanged.
- `app/engine/matcher.py`: settlement now requires a positive `R_plan` and
  passes the post-cost R-multiple to the bucket update.
- `SANDWICH_CONSTITUTION.md` → `1.2.0-LOCKED`; `LEARNING_ENGINE.md` →
  `1.6.0-LOCKED`; `RISK_MANAGEMENT.md` → `1.7.0-LOCKED`.
- `DECISIONS.md`: ADR-012 supersedes ADR-011 for classification; statistical
  tiering remains removed by ADR-011.
- `STRATEGY_SPECIFICATION.md` → `1.1.0-LOCKED`;
  `EXECUTION_SPECIFICATION.md` → `1.1.0-LOCKED`.

### Added

- `app/domain/signals.py`: deterministic `MarketView` and Decimal indicators
  (EMA9/20/50, RSI14, ATR, ADX/DI, Bollinger, BBW rank, Keltner, MACD,
  Supertrend, VWAP, Parkinson RV, day/3-day/swing ranges).
- `app/domain/triggers.py`: frozen technical trigger sets for all twenty
  strategies, crypto-adapted to 24/7 bars, 00:00 UTC days and nearest-expiry
  0DTE. Variant directions derive from the trigger when no explicit direction is
  configured.
- `app/engine/pipeline.py`: a candidate now requires both a trigger match and
  the frozen structural contract; a missing `MarketView` fails closed.
- `app/orchestrator.py`: builds one view per closed primary bar; public REST
  hydration now requests exactly 168 hours, retries on the next sweeper tick,
  and logs a warning on failure.
- `app/adapters/delta_client.py`: candle normalization uses
  `candle_start_time`; the WebSocket feed buffers the forming bar and emits only
  the previous closed bar.

### Tests

- R-multiple boundary and missing-R fail-closed tests.
- MarketView completeness, determinism and indicator-bound tests.
- All-twenty trigger catalogue and directional-variant tests.
- Closed-bar feed buffering and `candle_start_time` tests.
- 168-hour hydration, failure logging and retry tests.

---

## 2026-11-19 — CONSTITUTIONAL ALIGNMENT: NET-P&L OUTCOMES

### Changed

- `app/engine/scorecard.py`: trade classification is now the **sign of net
  realized P&L** (`>0` WIN, `<0` LOSS, `==0` SCRATCH). R-multiples are optional,
  nullable diagnostics and can no longer classify or gate a bucket.
- `app/engine/pipeline.py`: removed `bucket_priority` and all statistical
  dispatch tiers. Eligibility is the frozen structural set; dispatch order is
  registry order, then underlying. Structural leg ratios (`×1`, `×2`) are now
  applied by the resolver.
- `app/engine/matcher.py`: settlement now charges exit fees and GST, attributes
  entry GST per leg, records the entry regime and optional `R_plan`, computes
  net realized P&L, and updates the `(strategy, regime)` bucket plus one
  `score_events` row in the settlement transaction.
- `SANDWICH_CONSTITUTION.md` Article VI now states the net-P&L rule and the
  observational-only status of every statistical metric. Amended to
  `1.1.0-LOCKED`.
- `LEARNING_ENGINE.md`, `RISK_MANAGEMENT.md`, `ARCHITECTURE.md`,
  `PROJECT_OVERVIEW.md` and `DECISIONS.md` reconciled to ADR-011. ADR-009 is
  marked superseded.
- Added `STRATEGY_SPECIFICATION.md` and `EXECUTION_SPECIFICATION.md`, mirrored
  into `docs/` and pinned in `protected.manifest.json`.

### Fixed

- The learning loop had no runtime caller; closed trades now update their entry
  bucket atomically.
- Position metadata now carries `regime_id`, `r_plan_micro_usdt`,
  `underlying_mark_micro_usdt` and `entry_gst_micro_usdt` so net settlement is
  reproducible.
- Ratio structures are no longer executed 1×1.

### Tests

- Added sign-based classification, cost-sensitive classification, optional-R,
  bucket independence, restart persistence and duplicate-settlement tests.
- Added constitutional regression tests: statistics cannot size, rank, cull or
  override the Sentinel; sizing stays one baseline structure; 20/6/120 holds;
  open positions block `POWER_OFF`; no live execution path exists.

---

## 2026-11-19 — POWERSTATION LIFECYCLE WIRING (NO CODE)

### Recorded

- PowerStation is registered as a **process-lifecycle** controller only. Its
  `com.sandwich.server` LaunchAgent starts `python3 -m app.main` and stops the
  process with `SIGTERM`/`launchctl`; it does nothing else.
- PowerStation never calls `/api/power/state`, never sets `POWER_ON`,
  `POWER_OFF`, `AUTOTRADER_RUNNING` or `TAKE_BREAK`, and never bypasses the
  State Sentinel or `trg_power_off_guard`. Internal power state remains
  owner/dashboard authority through `POST /api/state`.
- ADR-008 (`POST /api/power/state`) remains unimplemented Phase 2 work; this
  change does not start Phase 2.
- No application code, endpoint, schema or migration changed. The agent source
  plist and `apps.json` entry live in the PowerStation repository.
- Verified round trip: start → `GET /api/health` on 6262 → stop → port closed,
  with `app_power_state` still `POWER_OFF`.

---

## 2026-11-19 — 0.19.0-PHASE5-STEP4 — LIVE BOOTSTRAP AND CUTOVER

### Added

- `app/engine/bootstrap.py`: deterministic 10,000 USDT paper account seeding,
  daily equity snapshots, monotonic peak equity, margin/tail-risk aggregation,
  live-ticker unrealized P&L and feed-derived oracle age.
- Statutory `USDT_INR_REFERENCE_RATE_PAISE` lookup with the frozen 8,850 paise
  fallback; no third-party FX HTTP call.
- Additive Phase-2 tables: `account_balances`, `account_equity_snapshots`,
  `system_config`, `trade_risk`. `001_schema.sql` remains frozen.
- Matcher now records parent margin/risk, debits paper fees and credits net
  settlement to the paper balance.
- `app/main.py` constructs the Orchestrator, attaches it to `Context`, binds the
  PowerGate lifecycle hook and tears it down on shutdown.
- `POWER_ON` syncs public instruments, backfills up to seven days of 5-minute
  candles, evaluates the regime immediately and subscribes to the nearest
  expiry within an ATM strike window.
- Live adapter normalization for Delta's nested asset objects, `contract_value`,
  nested `greeks`/`quotes`, USD settlement label and microsecond timestamps; the
  chart-history endpoint now uses `from`/`to` and columnar candles.
- `tests/smoke/` live suite: HTTP/CSP/SSE checks, port ownership and zero-worker
  `POWER_OFF` invariants.

### Boundaries

- No private, order, deposit, withdrawal or trading-key path was added.
- The 5-second oracle age and 1% divergence baseline remain unchanged (E4 open).
- TAKE_BREAK dispositions remain advisory (E11 open).
- Multi-underlying dispatch remains single-primary (BTCUSD) until the pipeline
  accepts a per-underlying oracle.

### Verification

- `make schema`: canonical §6 DDL regenerated.
- `make verify`: all doctrine gates pass.
- `make test`: full suite pass with the live smoke suite.

---

---

## 2026-11-19 — 0.18.0-PHASE5-STEP3 — REACTIVE TERMINAL

### Added

- `app/templates/index.html`: served dashboard shell with local favicon, wordmark,
  stylesheet and deferred `app.js`; tabbed overview, chain, 120-bucket matrix,
  positions, risk and system views. It replaces the stale `app/static/index.html`.
- `app/static/app.js`: one-shot read on load, `EventSource` telemetry, PowerGate
  controls, regime gauges, bucket heatmap, position ledger, depth-bar option
  chain and the `TAKE_BREAK` disposition modal. No timers, polling loops or
  third-party scripts.
- Read-only `GET /api/dashboard`, `/api/buckets`, `/api/positions`,
  `/api/chain` and `/api/telemetry`; strict `self`-only CSP.
- `/api/state` is loopback and same-origin only; foreign `Origin` headers are
  refused before any transition.
- SSE sends one coherent dashboard payload, pushes on state transitions and
  closes immediately when `POWER_OFF` is reached.
- `app/orchestrator.py` now persists `market_regime_history` rows and builds the
  option chain from real `instruments`, L2 books and ticker quotes.
- `app/web.py` gains an optional `attach_market()` seam and lock-serialized reads.
- Orchestrator ingestion and web transitions share a re-entrant SQLite lock seam
  for Step 5.4 wiring.
- 8 dashboard integration tests and 2 additional orchestrator tests, including
  cross-origin control refusal.

### Boundaries

- No port-6262 cutover; legacy PID `89295` remains untouched.
- No disposition persistence (decision E11 remains open); the modal is advisory.
- No new migration, no live venue writes and no synthetic prices.

### Verification

- `make verify`: all doctrine gates pass.
- `make test`: 217 tests pass; the two live 6262 smoke tests still skip.

---

---

## 2026-11-19 — 0.17.0-PHASE5-STEP2 — VISUAL IDENTITY

### Added

- `app/static/favicon.svg`: layered strata favicon with central live pulse.
- `app/static/logo.svg`: horizontal SANDWICH lockup, strata monogram, live dot and
  engine/port readout.
- `app/static/style.css`: self-contained Obsidian terminal theme with emerald,
  crimson, cyan and amber tokens; tabular monospace numerics; glass cards;
  directional tick flashes; depth-bar transitions; regime pulses; bucket heatmap,
  chain, gauge, PowerGate and break-modal styling.
- The three assets are hash-pinned in the protected manifest.

### Boundaries

- No inline scripts, CDN imports, external font payloads or UI wiring.
- No application/runtime logic changes or migration.

### Verification

- SVG XML parse validation passed.
- `make verify`: all doctrine gates pass.
- `make test`: passes with the existing live 6262 smoke skips.

---

---

## 2026-11-19 — 0.16.0-PHASE5-STEP1 — LIVE ORCHESTRATION

### Added

- `app/orchestrator.py`: lifecycle-gated feed worker, 2,016-bar candle ring,
  SQLite repair/hydration and 5-minute regime dispatch.
- 30-second horology sweeper using `evaluate_position_horology()` and
  `settle_parent()`; missing exit books skip instead of fabricating prices.
- `ResourceRegistry` ownership for feed/sweeper workers; `POWER_OFF` tears down
  both and reports zero active workers.
- `POWER_ON` starts feed/sweeper without dispatch; `AUTOTRADER_RUNNING` enables
  dispatch; `TAKE_BREAK` suspends dispatch while keeping telemetry.
- 6 targeted orchestrator tests: 2,016-bar cap/hydration, duplicate/old-bar
  rejection, zero-worker `POWER_OFF`, feed stop, running-only dispatch,
  `TAKE_BREAK` suspension and horology close.

### Boundaries

- No port-6262 cutover; legacy PID `89295` remains untouched.
- No new database migration.
- Live Greeks/IV and variant directions still fail closed when unavailable.

### Verification

- `make verify`: all doctrine gates pass.
- `make test`: passes with the existing live 6262 smoke skips.

---

---

## 2026-11-19 — 0.15.0-PHASE4-STEP4 — CANDIDATE DISPATCH PIPELINE

### Added

- `app/engine/pipeline.py`: 50-trade UTC-day ceiling, Tier 1/2/3 priority
  ordering, Layer 4 Sentinel interception and matcher handoff.
- Structural `ForwardProposalResolver` that resolves frozen strategy legs from
  the instrument cache, live order books and ticker Greeks/IV. Missing books,
  Greeks, IV or variant direction are skipped fail-closed; no predictive
  indicator fit was introduced.
- `CandidateProposal` and `PipelineRunResult` contracts.
- Matcher failures are rolled back by the matcher and recorded as `SYS` vetoes
  in `risk_events`.
- 9 pipeline/resolver tests covering the 50th/51st trade boundary, daily UTC
  rollover, Tier 1→2→3 ordering, Tier 3-only recovery, Sentinel veto isolation
  and structural proposal resolution.

### Boundaries

- No live execution, real balances or private endpoints.
- No database migration.
- Ticker Greeks/IV and directional variant choices remain caller-supplied
  inputs; absent values skip, never guess.

### Verification

- `make verify`: all doctrine gates pass.
- `make test`: passes with the existing live 6262 smoke skips.

---

---

## 2026-11-19 — 0.14.0-PHASE4-STEP3 — SESSION HOROLOGY

### Added

- `app/engine/horology.py`: pure `HorologyCheck` evaluation driven by the frozen
  `app.domain.strategies` family and `max_hold_minutes` registry.
- 15-minute expiry buffer: all exits at `min(family cap, expiry − 15m)`.
- Front-leg expiry support for calendar/diagonal positions, with back-leg
  sequence validation.
- Naive-UTC and aware-UTC timestamp support; no floating-point epoch seconds.
- Fail-closed `INVALID_TIME_SEQUENCE` for opened-after-current, current-after-
  expiry and opened-after-expiry inputs.
- 12 unit tests covering every frozen strategy, exact 07:45 UTC buffer behavior,
  time-stop precedence, calendar front/back legs, invalid sequences and unknown
  strategies.

### Notes

- The Step 4.3 memo's family grouping conflicts with the frozen strategy module;
  the module is authoritative. For example, `STRAT-15` is SCALP (30m) and
  `STRAT-19` is RANGE_THETA (12h), not SCALP.
- No database migration, pipeline or execution code.

### Verification

- `make verify`: all doctrine gates pass.
- `make test`: passes with the existing live 6262 smoke skips.

---

---

## 2026-11-19 — 0.13.0-PHASE4-STEP2 — DEPTH-AWARE PAPER MATCHER

### Amended

- ADR-010 and the frozen math documents now adopt the L2 depth-aware formula:
  half-spread, book-walk VWAP impact, 20-bps LTP floor and an illiquidity step
  when resting depth is insufficient. The old static/mark-floor formula is
  retired.

### Added

- `app/engine/matcher.py`: synthetic buy at ask + slippage, sell at bid −
  slippage, exact integer micro-USDT arithmetic.
- Atomic multi-leg parent transaction writing `orders` and `positions`.
- Taker fee cap, 18% GST, versioned `cost_model_version`, and close-time 1% TDS
  reserve in append-only `tax_reserve_entries` on positive net settlement.
- `contract_multiplier × 1e8` integer storage for fractional BTC/ETH contracts,
  with exact decimal text retained in `metadata_json`.
- 12 matcher tests covering all three slippage dominances, insufficient depth,
  crossed books, fills, fee caps, GST, close-time TDS, duplicate-parent rollback,
  invalid quantity and exact multiplier metadata.

### Boundaries

- No pipeline, horology, orchestration or live execution.
- No database migration.

### Verification

- `make verify`: all doctrine gates pass.
- `make test`: passes with the existing live 6262 smoke skips.

---

---

## 2026-11-19 — 0.12.0-PHASE4-STEP1 — EXPERIENCE SCORECARD

### Added

- `app/engine/scorecard.py`: atomic Article VI scorecard over
  `strategy_regime_matrix` and `score_events`.
- Exact R-multiple classification at `+0.35` / `-0.10` with a neutral scratch
  band, before any counter mutation.
- 10-step integer `+10` / `-5` promotions and demotions, with the opposite
  counter untouched.
- Single `BEGIN IMMEDIATE` transaction covering bucket update and append-only
  `score_events` insert; duplicate `trade_id` rolls the whole trade back.
- Observational Welford mean/sample variance/sample standard deviation and
  one-sided 95% Student's t LCB (`1.645` above 30 samples).
- 12 targeted tests covering boundaries, 10-win/10-loss cycles, scratch behavior,
  duplicate rollback, unknown buckets, invalid risk inputs, Welford/LCB and
  append-only events.

### Boundaries

- No matcher, pipeline, horology or execution engine yet.
- No database migration.

### Verification

- `make verify`: all doctrine gates pass.
- `make test`: passes with the existing live 6262 smoke skips.

---

---

## 2026-11-19 — 0.11.0-PHASE3-STEP3 — LAYER 4 SENTINEL

### Added

- `app/domain/sentinel.py`: pure immutable Layer 4 evaluator with
  `CandidateSnapshot`, `PortfolioState`, `OracleState`, `SentinelConfig` and
  `SentinelDecision`.
- Sequential Gates 1–7 plus the mark/index oracle guard, all using exact
  atomic-unit/decimal arithmetic.
- Boundary semantics: 5% daily loss and 10% drawdown veto at equality; 80%
  margin vetoes at equality; 8 portfolio / 2 strategy concurrency vetoes at
  equality; delta, tail, vega and oracle thresholds are strict upper bounds.
- Fail-closed handling for missing/null/non-finite inputs and calculation errors.
- Append-only `risk_events` integration via `record_decision()` and
  `evaluate_and_record()`; an audit write failure returns a system veto.
- 16 unit tests covering every gate, exact boundaries, first-violation order,
  unset vega cap, oracle divergence/staleness, malformed inputs and audit
  append-only behavior.

### Boundaries

- No signal evaluator, order matching, execution or migration.
- Layer 1/2 ranking does not grant permission; Layer 4 remains the sole veto.

### Verification

- `make verify`: all doctrine gates pass.
- `make test`: passes with the existing live 6262 smoke skips.

---

---

## 2026-11-19 — 0.10.0-PHASE3-STEP2 — TWENTY BOUNDED STRATEGY CONTRACTS

### Added

- `app/domain/strategies.py`: frozen 20-contract register from
  `ARCHITECTURE.md` §11.
- Leg topology relative to ATM (`CALL`/`PUT`, LONG/SHORT, ratios, near/far
  expiry) and a pure integer expiry payoff function.
- `L_max` formulas for long premium, debit, credit-width, iron condor and capped
  ratio structures.
- `RiskInputs`, `RiskBounds`, `l_max_atomic` and `risk_bounds` enforcing
  `0 < R_plan <= R_contract < infinity`.
- One-contract sizing lock, regime eligibility, family holding horizons and
  directional variants for expiry-day / squeeze / butterfly / epoch-open
  contracts.
- Registry validation rejecting naked short structures, duplicate IDs/names,
  invalid regimes and unbounded risk.

### Boundaries

- The frozen `ARCHITECTURE.md` 20-register is the source; the alternative Phase 3
  roadmap list was not used.
- No live signal evaluator, order matching, Layer 4 sentinel or migration.
- Payoff math is pure integer atomic-unit arithmetic.

### Verification

- 16 new strategy tests.
- `make verify`: all doctrine gates pass.
- `make test`: passes with the existing live 6262 smoke skips.

---

---

## 2026-11-19 — 0.9.0-PHASE3-STEP1 — REGIME ENGINE

### Added

- `app/domain/regimes.py`: stateless G0–G7 classifier with `Bar`,
  `RegimeFeatures`, `RegimeEvaluation`, `compute_features`,
  `classify_features` and `evaluate_regime`.
- Frozen 160-bar warm-up, 20-sample ATR percentile guard, 2,016-bar rolling cap
  and 5-second feed-latency guard.
- EMA20 3-bar slope, ADX/±DI(14), ATR(14), ATR(20) Keltner channels,
  Bollinger(20, 2σ), BBW percentile, volume SMA20 and ATR contraction.
- G1 requires ATR contraction; G2 requires an actual BBW 80th-percentile
  crossing; G5 is REG-03; G6 is REG-04; G7 returns `INSUFFICIENT_DATA`.
- 16 deterministic synthetic-bar tests covering G0, G1–G7, trend/range paths,
  feed latency, invalid OHLC, duplicates and the 2,016-bar cap.

### Boundaries

- No strategy evaluator and no Layer 4 sentinel yet.
- No database migration.
- The Phase 3 roadmap's 1-bar slope and G7 fallback were not adopted because they
  contradict the frozen `MARKET_REGIMES.md` and Article V.

### Verification

- `make verify`: all doctrine gates pass.
- `make test`: passes, with the live 6262 smoke tests skipped while the existing
  instance owns the port.

---

---

## 2026-11-19 — 0.8.0-MATH-AMENDMENT — R-MULTIPLE HURDLE & PRIORITY

### Amended

- `LEARNING_ENGINE.md` now classifies outcomes by R-multiple:
  WIN at `R_i >= +0.35`, SCRATCH in `[-0.10, +0.35)`, LOSS below `-0.10`.
- Article VI score mechanics remain strictly `0…9` counters and integer
  `+10/−5` after 10 qualifying wins/losses. The proposed 5-step half-point
  variant was rejected as a constitutional and schema conflict.
- Candidate selection is now a Tier 1 → Tier 2 → Tier 3 priority queue, not a
  hard `score >= 0` gate. Tier 3 recovery preserves zero retirement.
- `RISK_MANAGEMENT.md` records the same queue; Layer 4 remains the only
  execution veto.
- `DECISIONS.md` adds ADR-009 and corrects ADR-008 to the implemented webhook
  payload.
- `DATABASE_SCHEMA.md` records that `experience_score` remains an integer and
  `score_events.score_delta` stays `+10/−5/0`.

### Boundaries

- No schema migration or application-code mutation.
- No backtesting or retrospective fitting.
- No hard score veto; negative buckets remain eligible for recovery.

---

---

## 2026-11-19 — 0.7.0-PHASE2-STEP3 — POWERSTATION STATE WEBHOOK

### Added

- Loopback-only `POST /api/power/state` implementing ADR-008.
- Strict payload validation: `target_state` (`POWER_ON`/`POWER_OFF`), `source`
  (`POWERSTATION`) and UTC `timestamp_utc`.
- Active-position guard returns the required `409 Conflict` body when `POWER_OFF`
  is requested with any `status <> 'CLOSED'` row.
- Atomic transition and audit context: `source=POWERSTATION` and the normalized
  timestamp are written with the state change inside `BEGIN IMMEDIATE`.
- `ResourceRegistry` teardown for registered sockets, pollers or workers on
  `POWER_OFF`; server shutdown also tears resources down.
- Non-loopback requests are rejected with `403`; malformed payloads, unknown
  targets and non-UTC timestamps return `400`.
- 13 new unit/integration tests covering valid transitions, idempotency,
  rejection paths, active-position blocks, audit context and resource teardown.

### Boundaries

- No new database migration.
- No strategy, execution or ingestion worker code.
- The live port-6262 smoke suite remains skipped while the existing instance owns
  the port.

---

---

## 2026-11-19 — 0.6.0-PHASE2-STEP2 — READ-ONLY DELTA ADAPTER

### Added

- `app/adapters/delta_client.py`: public, read-only Delta Exchange India
  REST/WebSocket adapter.
- RFC 6455 stdlib WebSocket client with public subscription allowlist.
- Typed `InstrumentSpec`, `Ticker`, `OrderBook`, `OrderBookLevel` and `Candle`
  models using integer micro-USDT prices and exact `Decimal` contract multipliers.
- JSON parsing with `parse_float=Decimal`; Python floats are rejected in
  normalized money fields.
- Structured `AdapterError` diagnostics for transport, response and normalization
  failures; no automatic retries.
- Allowlist-only REST paths (`/v2/products`, `/v2/tickers`,
  `/v2/orderbook/{symbol}`, `/v2/chart/history`) and WebSocket channels
  (`v2/ticker`, `l2_updates`, `candlestick_5m`).
- Synthetic fixture unit and integration tests covering normalization, route
  guards, feed delivery, frame codec, transport failure and no-float money.

### Boundaries

- No API keys, signing/HMAC, private routes, order routing or balance mutation.
- No ingestion worker, strategy, scoring, execution or fee engine.
- No PowerStation webhook yet; that is Step 3.

### Verification

- `make verify`: all doctrine gates pass.
- `make test`: 96 tests pass; two live port-6262 smoke tests skip while the
  existing local instance owns the port.

---

---

## 2026-11-19 — 0.5.0-PHASE2-STEP1 — CRYPTO LEDGER MIGRATION

### Added

- `db/migrations/002_crypto_ledger.sql`, generated from `DATABASE_SCHEMA.md` §6.
- `strategy_regime_matrix` seeded with exactly 120 rows (20 strategies × 6
  regimes), counters and scores at zero.
- `score_events` with unique `trade_id` and append-only guards.
- `market_candles` with a seven-day insert guard and a rolling 2,016-bar cap.
- `orders`, `risk_events`, `market_regime_history`, `fx_conversions` and
  `tax_reserve_entries`.
- `fx_conversions` and `tax_reserve_entries` append-only guards.
- `db.py` now applies 001 + 002, verifies 120 buckets, 20 strategies, 6 regimes
  and all required triggers, and accepts only integer atomic money columns.
- Backward-compatibility test: a 001-only database keeps its legacy row when
  002 is applied, and a second boot does not reset a bucket score.

### Not included

- No Delta adapter and no PowerStation webhook yet; those are Steps 2 and 3.
- No application strategy or execution code.

### Verification

- `make schema`: both migrations generated.
- `make verify`: all doctrine gates pass.
- `make test`: pass, including the live smoke tests unless port 6262 is occupied.

---

---

## 2026-11-19 — 0.4.0-INIT — OWNER DETERMINATIONS E1–E6

### Recorded

- OD-E1: `_micro_usdt` primary contract ledger; `_paise` for INR; optional
  explicit `fx_conversions` bridge.
- OD-E2: Tier 1 taker and maker at 0.03% of notional, capped at 10% of premium.
- OD-E3: 1% TDS reserve on gross positive transfer settlements, out-of-band and
  excluded from margin; net paper capital reported post-TDS.
- OD-E4: net vega cap 5,000,000 micro-USDT per 1.0 vol point as the test baseline;
  unset remains fail-closed.
- OD-E5: contract multipliers come from instrument metadata; BTC 0.001 and ETH
  0.01 are test fallbacks only; missing production metadata is a veto.
- OD-E6: ADR-008 freezes `POST /api/power/state` as the loopback-only
  PowerStation control contract, with the existing State Sentinel and power
  guard as the only authority.

### Governance

- `OPEN_QUESTIONS.md` now maps the owner E1–E6 labels to the older OQ IDs.
- `DECISIONS.md` adds ADR-008 and updates ADR-006/007.
- No application code, strategy file or database migration was generated.
- Phase 2 remains locked until an explicit “proceed” instruction.

---

---

## 2026-11-19 — 0.3.0-INIT — CONSTITUTION & CRYPTO-MATH FREEZE

### Added

- `SANDWICH_CONSTITUTION.md` `1.0.0-LOCKED` with the ten inviolable articles:
  paper isolation, no backtesting, 7-day horizon, 20 strategies, 6 regimes,
  +10/−5 scoring, 50-trade ceiling, fail-closed Layer 4, 24/7 holding horizons,
  and PowerGate zero-CPU idle.
- `LEARNING_ENGINE.md` `1.0.0-LOCKED`: 120-bucket registers, atomic win/loss SQL,
  exact-scratch law, `R_plan`/`R_contract`, Delta fee/slippage formulas,
  Welford diagnostics and the Student's t LCB table.
- `RISK_MANAGEMENT.md` `1.0.0-LOCKED`: seven pre-trade gates, fail-closed
  protocol, family maximum holding horizons, 08:00 UTC settlement buffer and
  funding/cost treatment.
- `MARKET_REGIMES.md` `1.0.0-LOCKED`: six regimes, G0–G7 waterfall, 2,016-bar
  cap, 160-bar warm-up and fail-closed `INSUFFICIENT_DATA`.
- `DECISIONS.md` `4.0.0-LOCKED`: ADR-001–ADR-007 freezing port 6262, the 120
  buckets and the crypto math.
- `DATABASE_SCHEMA.md` `2.1.0-LOCKED`: frozen Phase 2 contract for
  `strategy_regime_matrix`, `score_events`, `trades`, `market_candles` and
  `risk_events`.

### Freeze rules

- Sizing is locked at one baseline contract per parent trade.
- The daily target is a 50-trade hunting ceiling, never a quota.
- Net vega is a fail-closed configured gate; absence of a cap is a veto.
- The physical DDL block and generated migration are unchanged in this phase.
  No application code, strategy files or new migrations were generated.
- All new documents are root canonical and mirrored byte-identically into
  `docs/`.

---

---

## 2026-11-19 — 0.2.0-INIT — DELTA INDIA CRYPTO PIVOT

### Changed

- Domain pivoted exclusively to **Delta Exchange India** crypto derivatives:
  BTC and ETH options plus BTC/ETH perpetual futures for reference/hedge.
- Public read-only REST and WebSocket endpoints pinned:
  `https://api.india.delta.exchange` and
  `wss://socket.india.delta.exchange`.
- Private execution, order, deposit, withdrawal and trading-credential surfaces
  are hard-blocked.
- Session model replaced with continuous 24/7 operation: synthetic accounting
  epoch at 00:00 UTC, contract settlement at 08:00 UTC, funding at 00:00,
  08:00 and 16:00 UTC. Multi-day holds are permitted; options settle at expiry.
- Memory ceiling recalculated to 2,016 five-minute bars over seven calendar days;
  warm-up remains 160 bars.
- Integer accounting expanded to paise (INR), micro-USDT (USDT, 10^6) and
  satoshi (BTC base quantity, 10^8).
- Risk sentinel adapted with a 5% daily-epoch loss cap, 10% trailing drawdown,
  80% margin utilisation, position limits, net-delta and tail-risk caps, plus a
  mark/index divergence guard and funding accrual.
- Fee engine replaced with versioned Delta maker/taker fees, 18% GST, 1% TDS
  where applicable, 30% VDA reporting, funding and L2 depth-aware slippage.
- The twenty bounded option structures are mapped to BTC/ETH contracts with `W`
  sourced from instrument metadata and universal atomic-unit sizing.

### Schema

- `instruments` added for BTC/ETH calls, puts and perpetuals.
- `funding_rates` added for 8-hour funding cycles.
- `positions` extended with crypto symbols, underlying, settlement currency,
  strike, multiplier, lot, satoshi quantity and micro-USDT values.
- `ledger_entries` now supports USDT and INR rows with mutually exclusive scales.
- `system_state` records epoch, settlement and funding timestamps.
- `trg_power_off_guard` and all fail-closed constraints preserved.
- `DATABASE_SCHEMA.md` regenerated into `db/migrations/001_schema.sql`.

### Governance

- `T-DOC-03` now blocks private execution, deposit, withdrawal and credential
  tokens in code.
- `T-DOC-08` now scrubs the legacy venue vocabulary in addition to source
  identity and the legacy port.
- `T-DOC-09` blocks premature crypto implementation modules.
- `T-DOC-12` pins the Delta India public REST/WebSocket endpoints.
- No live trading code, strategy implementation, ingestion worker or execution
  engine was added.

### Verification

- `make verify`: all doctrine gates pass.
- `make test`: passes.
- Backup archive recorded in `~/Dashboard/TradingBackups/Sandwich/`.

---

## 2026-11-19 — 0.1.1-INIT — PRIOR RESOLVED BASELINE (SUPERSEDED)

### Note

The earlier quantitative baseline was withdrawn by the crypto pivot. Its venue,
session, contract widths and statutory schedule are no longer part of Sandwich.
The retained pieces are the governance invariants, PowerGate, integer-accounting
principle, forward-only learning and checksummed backup pipeline.

### Retained

- Protected-document hashes and byte-identical mirrors.
- Fixed local port 6262 and fail-closed bind policy.
- `POWER_OFF` terminal-position guard.
- 20 × 6 isolated scoring matrix and +10/−5 experience mechanics.
- No-backtesting and seven-calendar-day memory laws.

---

## 2026-11-19 — 0.1.0-INIT — INITIAL GOVERNANCE SUITE

- Constitution, project overview, architecture, ADR register and open questions.
- Mirror protocol and SHA-256 protected manifest.
- CI gates for paper isolation, mirrors, schema sync, identity scrub, zero
  background work, port pin and secret leakage.
- No runtime/application code was generated in this phase.

---

## 2026-11-19 — 0.0.1 — ARCHITECTURAL SCAFFOLD

- Independent repository and fresh root commit.
- Loopback server bound strictly to `127.0.0.1:6262`.
- Four-tier PowerGate with `POWER_OFF`, `POWER_ON`, `AUTOTRADER_RUNNING` and
  `TAKE_BREAK`, including the active-position guard and transition audit.
- SQLite harness with WAL, `synchronous = FULL`, integer atomic-unit accounting,
  ISO-8601 UTC timestamps and generated migration.
- Protected manifest, root/docs mirror tooling, credential redaction and
  checksummed backup/restore/prune with `SHA256SUMS`.
- Unit, doctrine and integration test suites.

---

## Release Gate

`make verify && make test`, with the integration smoke test running against port
6262. Backups are one checksummed zip per run in
`~/Dashboard/TradingBackups/Sandwich/`.
