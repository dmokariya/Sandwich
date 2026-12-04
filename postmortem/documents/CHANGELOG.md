# SANDWICH — CHANGELOG

All notable changes are recorded here. Dates are UTC.

---

## 2026-12-04 — PROJECT CLOSED: FINAL EVIDENCE AND POSTMORTEM

- The project is closed. The runtime was placed in `POWER_OFF`
  (`AUTOTRADER_RUNNING -> POWER_OFF`, `resources_torn_down: true`), the
  `com.sandwich.server` launchd job was unloaded, and the process was stopped.
  Port 6262 is free; 0 positions were open; `shutdown_clean = 1`.
- Final closed-trade evidence: 509 positions, 482 scored (41 WIN / 425 LOSS /
  16 SCRATCH), 8.51% win rate, profit factor 0.110, net
  **−81.533841 USDT** on a 21,299.435028 USDT starting NAV (−0.383%), on
  10,000 USDT trading capital (−0.816%).
- Loss concentration: `SOLUSD` −53.68 USDT (65.9%); `STRAT-15` and `STRAT-02`
  together −60.68 USDT (74.4%). Fees were 17.12 USDT; gross trading P&L before
  fees was still −64.25 USDT.
- The documented `TAKE_BREAK` resume gate was not met. Trading resumed on
  2026-11-25T14:15Z after a two-hour pause and continued to 2026-12-04. This is
  recorded as a governance finding in the postmortem.
- Operational evidence: 2,812 ERROR rows, overwhelmingly public-feed crashes;
  the final feed crash at 2026-12-04T09:44:09Z left the process listening and
  reporting healthy with a dead feed thread. v3.0.17/v3.0.18 discovery and
  watchdog fixes are recorded above.
- Final verification: `make test` = 453 tests, OK, 28.010 s; `make verify` =
  all doctrine gates passed (19/19 protected hashes, 19/19 mirrors) on the
  pre-archive tree; `PRAGMA integrity_check = ok`; one verified backup written.
- Final state frozen in `postmortem/`: `POSTMORTEM.md`, `EVIDENCE.md`,
  `evidence/queries.sql`, `evidence/final_metrics.json`, final `/api/*`
  snapshots, and the moved root specifications under `documents/`.
- No strategy, execution, risk or state-machine behaviour changed by this
  entry. It records the closure and its evidence only.

---

## 2026-11-27 — STARTUP HANDSHAKE: BIND BEFORE WARM-UP

- `app/main.py`: the loopback port is now bound before the seven-day candle
  warm-up and worker start. `create_app` gained `start_lifecycle=False`, and
  `serve` runs `activate_lifecycle` only after `web.build_server` has opened
  127.0.0.1:6262. PowerStation treats an open port as the start signal; the
  previous 28-60 s bind delay made it record a healthy boot as failed and
  spawn a duplicate, which then failed with `PortInUseError`.
- `app/main.py`: the lifecycle activation and boot report are separate helpers
  so the same power-on, `POWER_OFF` recovery and audit behaviour runs either
  inline (tests) or after the bind (production).
- `app/adapters/delta_client.py`: `fetch_ticker` rejects a `null` result with a
  structured `ResponseError`. Delta returns `result: null` for expired
  contracts, so the boot exit review raised `TypeError` while settling the
  three 2026-11-26 BTC options.
- `scripts/watchdog.sh`: read-only. It reports `/api/health` and exits 1 when
  unhealthy; it never kills a process or starts an instance. PowerStation is
  the only lifecycle owner. `scripts/com.sandwich.watchdog.plist` and the
  `make watchdog-install` target are removed; the installed launchd job was
  unloaded. The 60 s watchdog was racing boot and spawning duplicate copies.
- `com.sandwich.server`: launchd override re-enabled so PowerStation can
  bootstrap the dedicated server agent again.
- `tests/unit/test_boot.py`: deferred lifecycle leaves the app `POWER_OFF` with
  zero workers; `serve` calls build_server before activation.
- `tests/unit/test_delta_client.py`: a `null` ticker result is a clean
  `ResponseError`.

---

## 2026-11-25 — DISCOVERY 3.0.17: PAYLOAD CEILING AND VENUE ISOLATION

- `app/adapters/delta_client.py`: raise the public REST body ceiling from 5 MB
  to 32 MB. Delta `/v2/products` grows as options are listed; it crossed the
  5 MB ceiling on 2026-11-24, so Delta discovery returned zero products for
  ~21 hours until the 12:00 UTC expiry shrank the payload. The error was
  invisible because the failure reason was overwritten with
  `NO_PERSISTED_INSTRUMENTS`.
- `app/orchestrator.py`: a failed venue fetch no longer deactivates that
  venue's instruments. Only exchanges that answered retire their own rows, so
  one venue outage cannot empty the feed or the dynamic universe. Fetch
  failures are logged with a traceback and the health row keeps the real
  error. An empty product list is treated as a failure, not a successful
  empty market.
- `app/main.py`: a persisted `TAKE_BREAK` now survives a restart. Auto-start
  no longer overrides an owner pause; the break keeps workers and assessments
  live while dispatch stays disabled.
- `tests/unit/test_delta_client.py`: a 6 MB public payload is accepted.
- `tests/unit/test_engine3.py`: a failed Delta fetch preserves its active
  instruments and health detail while another venue still persists.
- `tests/unit/test_boot.py`: boot from `TAKE_BREAK` stays in `TAKE_BREAK`.

---

## 2026-11-25 — OWNER DECISION: RESEARCH PAUSE (TAKE_BREAK)

- The deduplicated 2026-11-20–24 paper sample is 35 unique underlying/bar
  signals: 2 wins / 33 losses, −4.94 USDT. The raw 129 parents are not
  independent observations and cannot attribute edge to individual strategies.
- The autotrader is in `TAKE_BREAK`. Workers, candle rings, regimes,
  assessments, the funnel and the dashboard remain live; new dispatch is
  disabled.
- No strategy is culled. The strategy register, the observational score/LCB
  law and all 120 strategy/regime buckets remain intact. This is a state
  decision, not a statistical suspension.
- Resume only after a forward sample under the one-parent-per-underlying and
  0.25% daily-loss floor demonstrates positive expectancy. The owner performs
  the `POWER_ON → AUTOTRADER_RUNNING` transition from the dashboard.

---

## 2026-11-25 — RISK FLOOR, STALE-FEED EXITS AND WATCHDOG

- `app/main.py`: production boot now applies `max_positions_per_underlying=1`
  and `max_daily_loss_pct=0.0025` (0.25% of start-of-day equity). The Sentinel's
  documented maximum envelope is unchanged.
- `app/orchestrator.py`: tracks the last public event and, when the WebSocket is
  stale for more than 30 s, drops the frozen L2 books for open position symbols
  so the position manager uses the REST-refreshed tickers instead. Stops are
  no longer silently skipped across a feed gap.
- `app/orchestrator.py`: the four frozen perpetuals and the Delta INR pairs are
  always retained in the dynamic universe and in the public feed scope. A
  discovery sweep that cannot score their tickers can no longer leave the feed
  empty and fail auto-start with `READ_ONLY_VIOLATION`.
- `scripts/watchdog.sh` and `make watchdog`: one-shot health check that kills
  the process on `127.0.0.1:6262` and starts one fresh instance when
  `/api/health` does not answer within five seconds. It never touches other
  projects or ports.
- `scripts/com.sandwich.watchdog.plist` and `make watchdog-install`: the
  launchd agent runs the check every 60 s. The installed job is local to
  this machine and only signals port 6262.
- `RISK_MANAGEMENT.md`: owner amendment recording the production floor.
- `tests/unit/test_boot.py`, `tests/unit/test_orchestrator.py`: pin the risk
  values and the stale-book drop.

---

## 2026-11-20 — DASHBOARD: PRIMARY REGIME CARD

- `app/web.py`: `latest_regime` now prefers the attached orchestrator's
  primary symbol (`BTCUSD`) instead of the newest row across the entire dynamic
  universe. A dynamic symbol with 25 bars could otherwise make the regime card
  show `WARMUP 25/160` while BTCUSD had 2,016 bars and a classified regime.
  The query falls back to the global latest row when no market is attached or
  the primary has no history.
- `tests/integration/test_dashboard.py`: pins the primary-symbol preference.

---

## 2026-11-20 — FEED RECOVERY: BOUNDED CLOSED-BAR CATCH-UP

- `app/orchestrator.py`: after a WebSocket gap, `_catch_up_closed_bars` no
  longer scans the entire dynamic universe with a two-hour REST fetch and a
  full assessment per symbol. It now recovers only the execution symbols — the
  four frozen perpetuals, the native INR pairs and any instrument with an open
  position — and caps each sweep at `CATCH_UP_BATCH = 8` fetches and
  `CATCH_UP_SECONDS = 5.0`. The live feed and the 7-day backfill own the
  remaining dynamic symbols.
- This prevents a single long outage from pinning the sweep thread and
  starving the HTTP server and the feed reconnect path with thousands of
  sequential REST calls and assessments.
- `tests/unit/test_orchestrator.py`: pins the recovery set to the execution
  symbols and excludes dynamic instruments.

---

## 2026-11-20 — OWNER AMENDMENT: HIGH_VOLATILITY FOR REG-01 DIRECTIONAL STRATEGIES

- `app/domain/strategies.py`: `STRAT-01`, `STRAT-03`, `STRAT-12`, `STRAT-15`,
  `STRAT-18` and `STRAT-20` now also accept the `HIGH_VOLATILITY` assessment
  state. Their REG-01 eligibility, triggers and risk limits are unchanged; the
  state veto was the only change. `STRAT-05` remains `RANGE`/`NEUTRAL` only
  because high volatility contradicts its credit-spread thesis.
- `STRATEGY_SPECIFICATION.md`: the assessment-entry table now records the
  widened states.
- Reason: the G7 continuity ladder maps ADX 20–25 bars to REG-01 while the
  directional intelligence labels ATR-percentile ≥85 bars `HIGH_VOLATILITY`.
  No strategy was both REG-01-eligible and `HIGH_VOLATILITY`-compatible, so the
  engine produced zero strategy signals and zero candidates for the whole
  high-volatility session.
- `tests/unit/test_strategies.py`: pins the widened set and the STRAT-05
  exclusion.

---

## 2026-11-20 — EXECUTION MATH, COST GATE AND SEPARATE WALLET MIRRORS

- `app/engine/pipeline.py`: direct (perp/spot/INR) stop, target and liquidation
  price distances now divide atomic amounts by `MULTIPLIER_SCALE` (1e8), not
  `MICRO` (1e6). A 0.30% planned loss is now a 0.30% price move instead of
  0.003%; the same conversion applies to native INR paise. This is the root
  cause of the 00:23–02:04 UTC run's instant stop-outs and false
  `PROFIT_TARGET` exits.
- `app/engine/pipeline.py`: `EDGE_BELOW_COSTS` fails closed before dispatch when
  the planned target cannot cover round-trip fees, GST and exit slippage.
  Options use every leg's top-of-book premium; direct instruments use the
  `DirectConfig` rates and 20-bps exit floor.
- `app/engine/matcher.py` and `app/engine/direct.py`:
  `estimate_round_trip_friction` helpers. The option helper charges entry+exit
  fees and GST per leg plus one exit slippage; the direct helper does the same
  for the entry/exit side rates.
- `app/engine/pipeline.py`: stablecoin and fiat base assets (`USDC`, `USDT`,
  `FDUSD`, `DAI`, `TUSD`, `USDP`, `PYUSD`, `USD1`, `RLUSD`, `USD`, `EUR`,
  `GBP`, `INR`) never enter the directional dispatch universe.
- `app/domain/wallet.py`, `app/engine/direct.py`: the legacy account mirror now
  keeps USDT-only cash in the `USDT` row and INR in a separate `INR` row.
  `reconciliation` reports `usdt_cash_micro_usdt`, `inr_cash_paise`,
  `account_inr_paise` and both differences; total cash remains the NAV. Ten
  lakh INR is no longer relabelled as ~11,299 USDT.
- `app/static/app.js`: the wallet reconciliation table shows USDT wallets, the
  INR wallet, wallet cash (NAV), both legacy mirrors and both differences.
  `protected.manifest.json` re-pinned by `make pin`.
- `tests/unit/test_cost_gate.py` (new), plus updated fixtures in
  `test_pipeline.py`, `test_pipeline_expansion.py`, `test_constitutional_alignment.py`,
  `test_engine3.py`, `test_wallet.py` and `test_every_strategy.py`.
- `make verify` passes; 443 unit/integration/doctrine tests pass.

---

## 2026-11-20 — DISPATCH NOISE: UNORACLED SYMBOLS PARKED

- `app/orchestrator.py`: a symbol whose oracle cannot resolve is skipped after
  one warning instead of retrying (and logging) every bars sweep. The retry
  window is 60 s for the frozen execution underlyings, 300 s for other venues
  and 30 min for a dynamic Delta perp outside the oracle register, which can
  never resolve without an owner amendment. A restored oracle emits one INFO
  row. `pipeline_funnel` counts one rejection per blocked window rather than
  one per bar.
- `tests/unit/test_orchestrator.py`: covers the one-warning, no-dispatch path
  for a dynamic Delta perp.

---

## 2026-11-20 — DURABLE OPERATIONAL LOGGING (OWNER-AUTHORISED)

- `app/logbook.py`: new auditability module. Every runtime event is written to
  `system_logs` with level, subsystem, message and JSON metadata, and mirrored
  to a rotating `logs/sandwich.log` (5 MB × 5). Exceptions carry type, message
  and a bounded traceback; the project `Redactor` is applied to both channels.
  Logging never raises into a business path.
- `app/orchestrator.py`: feed crashes, sweep-step failures, discovery and
  hydration errors, ticker/quote refreshes, dispatch cycles, horology sweeps,
  scorecard bookkeeping and dashboard notify failures are now recorded with
  tracebacks instead of `pass`.
- `app/web.py`: unhandled GET/POST failures return `500 internal_error` and are
  logged; chain, capability, wallet, telemetry and lifecycle fallbacks are
  logged. New `GET /api/logs` supports `level`, `subsystem`, `contains`,
  `limit` and `since_id`; metadata (including tracebacks) is returned.
- `app/engine/{pipeline,position_manager,matcher,direct}.py`: silent
  trigger, provider, automatic-exit, learning and funding fallbacks now emit
  file-logged exceptions.
- `app/main.py`: boot failures, auto-start failures and shutdown failures are
  recorded; boot and shutdown success are INFO events.
- `tools/logs.py` and `make logs`: read-only log browser with filters and
  optional tracebacks.
- `tests/unit/test_logbook.py`, `tests/integration/test_dashboard.py`: coverage
  for persistence, redaction, tracebacks, filtering and the `/api/logs` route.
- This change adds observability only. It does not alter strategy, sizing,
  execution, risk or state-machine behaviour.

---

## 2026-11-20 — SCOPE DECISION: OUT-OF-SCOPE ITEMS MARKED NOT TO BE DONE

ADR-024 removes Binance options, cross-quote spot, full-universe assessment,
live 50-entry evidence, post-follow-up live evidence, dated-futures execution,
full rate-limit/concurrency coverage, live listing-refresh evidence and
single-session multi-venue evidence from the active backlog. Native INR spot
accounting and INR reconciliation remain the only implementation obligations.

## 2026-11-20 — CANDLE ASSESSMENT EXECUTION & SPOT CONVERSION
- `app/engine/pipeline.py`: Enabled directional assessment entry pathway (`_assessment_entry`) to convert candle trend assessments into paper candidates for compatible strategies; added spot turnover floor and INR ticker turnover conversion.
- `tests/unit/test_pipeline_expansion.py`: Added acceptance test for directional assessment entry path.

## 2026-11-20 — ACTIVE ENGINE: DIRECTIONAL INTELLIGENCE, CLASSES, EXITS, CAPACITY

Owner amendment **2.0.0**. The engine now evaluates every authorised underlying
independently and manages its own positions. Paper-only execution is unchanged.

### Fixed (implementation defects found by the live audit)

- `market_views` were keyed by venue symbol (`BTCUSD`) while the resolver looked
  them up by underlying (`BTC`), so no candidate could ever resolve. Views and
  assessments are now keyed by underlying.
- Only `BTCUSD` dispatched; ETH, SOL and XRP were evaluated but never traded.
  Each closed bar now dispatches its own underlying with its own regime.
- The parent trade id was `strategy:underlying:direction:expiry`, so the second
  opportunity in an expiry was a permanent duplicate. `signal_key` (unique
  event) and `trade_id` (derived) are now separate.
- The daily counter used UTC midnight. It now uses the Asia/Kolkata calendar day
  (+05:30, no DST).
- Every candidate in a batch used the snapshot built before the first fill. The
  portfolio and oracle are rebuilt before each candidate and after each fill.
- No executable stop, target, trailing stop, expiry settlement or risk-off exit
  existed. `app/engine/position_manager.py` now owns all of them.
- Contradictory STRAT-05/06 triggers (band touch plus an RSI that contradicts
  the touch) were corrected to a documented bounce/back-test band.

### Added

- `app/domain/intelligence.py`: EMA 9/20/50/200, slopes/crossovers, VWAP, RSI,
  ADX/DI, MACD, ATR/volatility, Bollinger bandwidth, candle anatomy, swing
  structure, S/R, breakout/breakdown, volume and 15m/1h agreement; six states,
  a 0–100 confidence and signed observations.
- `app/domain/venue.py`: public discovery, class eligibility and the capability
  matrix (including honest `NOT_AVAILABLE` for BTCETH and USDTINR).
- `app/engine/direct.py`: perpetual and spot paper execution, funding, margin,
  cash/inventory accounting and exact settlement.
- `app/engine/position_manager.py`: stop/target/trail/time/expiry/risk-off exits.
- `app/engine/funnel.py`: persisted stage/reason counters keyed by IST day.
- Migration 004: `signal_events`, `market_assessments`, `pipeline_funnel`,
  `exit_events`, `funding_payments`, `bucket_events`,
  `instrument_capabilities`; append-only guards.
- `SPOT` instrument class and `quote_currency`; migration 003 widened.
- Capacity 20 (4 per strategy, 8 per underlying) with Gates 8–11.
- G7 continuity ladder for live classification (frozen waterfall untouched).
- Dashboard: directional assessments, funnel, rejection reasons, promotion/
  demotion counts and the capability matrix.

### Tests

- New: intelligence, venue/capability, direct accounting, position manager,
  every-strategy resolution, pipeline expansion (independent underlyings, 50
  sequential entries with capacity recycling, IST reset, duplicate/new signal
  identity, stale snapshot, concentration veto), acceptance (atomic multi-leg,
  fees once, idempotent learning, restart, paper-only).

### Not done / verified limits

- Live INR spot routing is fail-closed pending the statutory conversion wiring;
  the USDT-equivalent accounting path is implemented and tested.
- Paper fills are all-or-nothing; partial fills are not simulated.
- The 50-entry target is operationally supported and demonstrated with
  deterministic fixtures; no claim is made that a live market session reached 50.

---

## 2026-11-20 — AUTOTRADER ON BY DEFAULT; POWER SWITCHES REMOVED FROM UI

### Changed

- Boot now passes through `POWER_ON` and lands in **`AUTOTRADER_RUNNING`**
  (`app/main.py:start_autotrader`, audited `source=BOOT auto_start`). A resumed
  `TAKE_BREAK` also returns to the autotrader.
- An external PowerStation `POWER_ON` auto-advances to `AUTOTRADER_RUNNING`
  after the validated transition, audited separately. `POWER_ON` is a transient
  step, not an idle mode; the four states, their edges and the `POWER_OFF`
  position guard are unchanged.
- Dashboard: `POWER_OFF` and `POWER_ON` buttons removed. The trading row now
  offers only **AUTOTRADER ON** and **TAKE_BREAK**; stopping the application is a
  PowerStation command. The break modal button is now “Resume autotrader”.
- Status: the bottom bar renders `AUTOTRADER ON` / `BREAK` / `OFF` from the
  actual power state, and the header pill shows `AUTOTRADER ON` for
  `AUTOTRADER_RUNNING`.
- `create_app(auto_start=...)` lets tests boot without starting feed workers.
  Boot-policy tests call `start_autotrader` directly instead of opening sockets.

### Semantics (unchanged)

`POWER_OFF` is the only zero-CPU idle state: no workers, no sockets, no timers.
`POWER_ON` means powered with workers stopped. `AUTOTRADER_RUNNING` permits
evaluation workers and paper entries. `TAKE_BREAK` pauses entries pending
position dispositions. Only `POWER_OFF` is refused with open positions.

---

## 2026-11-20 — DATA SURFACE AUDIT: STORED STATE NOW RENDERED

### Added

- `GET /api/trades`: closed parents from `score_events` with the authoritative
  post-cost `R_i`, `R_plan`, net PnL, summed fees and funding, outcome and close
  time.
- `GET /api/risk`: `risk_events` approvals/vetoes with exact gate id, reason,
  candidate and cost-model version, plus recent `system_logs`.
- `GET /api/ledger`: recent `ledger_entries` (the wallet ledger) and
  `funding_rates` cycles.
- Open positions now carry the Article IX exit window: family cap, contract
  expiry, `min(cap, expiry − 15 min)`, the governing rule, seconds remaining and
  minutes to settlement, plus `R_plan`, fees and funding per leg.
- Strike ladder now shows per-strike open interest, 24h turnover and the widest
  leg spread in bps of underlying notional (Liquidity Gate L-3/L-5/L-6), with
  per-leg values in the payload.
- Dashboard: new Trades tab (closed trades and ledger/funding) and Risk tab
  tables (gate verdicts and system log). Position rows show a live exit
  countdown and cost column. Matrix counters render as `Wn/10 · Ln/10`, with
  promotions/demotions in the tooltip.

### Added — capital surface

- `GET /api/finance`: statutory `USDT_INR_REFERENCE_RATE_PAISE` with its source
  (`system_config` or the frozen 8850 fallback), up to 90 daily
  `account_equity_snapshots`, recent `tax_reserve_entries` and `fx_conversions`.
- Overview gains a Capital section: an SVG equity curve (cash + unrealized,
  latest value, range) and the statutory reference card. Both render only what
  the tables hold; an empty table shows "No daily snapshots yet".

### Compliance

- Article X: no new pollers. The exit countdown is a single `setTimeout` chain
  that stops immediately in `POWER_OFF` and only runs while positions exist,
  matching the existing scan countdown. The server additions are request-driven
  reads; no worker or timer was added.
- Article VI: the matrix carries an explicit diagnostics-only notice; balances
  remain in the telemetry bar and ledger, visually separate from score cells.

### Pinned assets

`app/templates/index.html`, `app/static/app.js` and `app/static/style.css` are
protected. Their hashes changed and were re-pinned with `make pin`; `make
verify` and the doctrine suite confirm the new manifest.

---

## 2026-11-19 — REGIME DIAGNOSTICS INSTEAD OF A BARE INSUFFICIENT_DATA

### Added

- `app/domain/regimes.py`: `RegimeDiagnostic(code, missing, detail, action)` on
  every `RegimeEvaluation`. The fail-closed state now names the cause and the
  remedy: `NO_BARS`, `WARMUP` (`n/160` plus estimated wait), `FEED_STALLED`
  (observed latency vs the 5.0 s gate), `DUPLICATE_BARS`, `INVALID_BARS`,
  `INDICATORS_UNAVAILABLE` (named indicators), `NO_MATCH` (nearest failing
  condition: 20–25 ADX dead zone, the 35–65 ATR transition band, non-flat
  averages, missing direction) and `CLASSIFIED`.
- `app/orchestrator.py`: the per-underlying diagnostic is persisted in
  `market_regime_history.indicators_json` and exposed in telemetry as
  `scan.diagnostic`, `scan.regime_code` and `scan.underlyings`.
- `app/web.py`: `latest_regime()` returns the persisted diagnostic and a
  `NO_BARS` default when no evaluation exists.
- Dashboard: the regime badge shows the specific code, and a hint strip under
  Market Dials prints the detail, missing inputs and the action. No polling,
  no innerHTML, no fabricated state.
- `tests/unit/test_regime_diagnostics.py` (12 tests) and a dashboard
  integration test for the persisted round-trip.

### Changed

- `MARKET_REGIMES.md` `1.2.0-LOCKED`: documents the diagnostic contract. The
  state names, gates, thresholds and dispatch rules are unchanged; the
  diagnostic is observational only.

---

## 2026-11-19 — OWNER AMENDMENT 1.3.0 — UNIVERSE REGISTER AND LIQUIDITY GATE

### Added

- `SANDWICH_CONSTITUTION.md` `1.3.0-LOCKED`: Article IV §4.5 replaced by a
  pinned **verified-chain register** (Annex A) plus the exact permitted role of
  perpetual futures; new **§4.6 Liquidity Gate L-1…L-7**; new **§4.7 runtime
  universe immutability**; Article IX §9.2 corrected to the venue's real
  settlement times (BTC/ETH options **12:00 UTC / 17:30 IST**, XAUT 16:00 UTC)
  read from `expiry_at`; Schedule A now cites ADR-012 and Annex A; Schedule B
  gains the three enforcement rows; Annex A (`A-1.0`) registers options on BTC
  and ETH and hedge-only perpetuals on BTC, ETH, SOL and XRP. Owner decision:
  Variant B-0 — exactly 20 strategies and 120 buckets preserved.
- `app/domain/universe.py`: single frozen register (`OPTION_UNDERLYINGS`,
  `HEDGE_UNDERLYINGS`, `UNDERLYINGS`, `PERPETUAL_SYMBOLS`,
  `normalize_underlying`). `delta_client`, `matcher`, `sentinel`, `bootstrap`
  and `orchestrator` now read it instead of local BTC/ETH tuples.
- `app/engine/pipeline.py`: `LiquidityConfig`, `LiquidityVerdict`,
  `LiquidityGate` and `SETTLEMENT_BUFFER`. The resolver enforces L-1 (expiry
  beyond the 15-minute buffer), L-2 (two-sided quote), L-3 (spread ≤ 5 bps of
  the underlying index, not of the premium), L-4 (top-of-book size covers the
  leg quantity), L-5 (expiry turnover ≥ 1,000,000 USD and OI ≥ 250,000 USD),
  L-6 (leg OI ≥ the lower of 50,000 USD and 25% of `L_max`) and exposes L-7 for
  perpetual hedges. Rejections are reported with their `L-*` id in the cycle's
  veto list; a failing leg skips the parent and is never substituted.
- `app/adapters/delta_client.py`: `Ticker` now carries
  `turnover_24h_micro_usdt`, `open_interest_micro_usdt`, `bid_size_contracts`
  and `ask_size_contracts`, parsed from the public ticker. Missing values fail
  the Gate closed; they are never defaulted.
- `db/migrations/003_underlying_check.sql` (generated): widens the four
  `underlying` CHECK constraints to `('BTC','ETH','SOL','XRP')` by
  copy-and-rename, recreating every index and trigger.
- `tests/unit/test_liquidity_gate.py`: 20 tests covering L-2…L-7, exact
  underlying tokenisation, ticker liquidity parsing, resolver rejection and the
  settlement-buffer rule.

### Changed

- `DATABASE_SCHEMA.md` `3.2.0-LOCKED`: register list in §2.1, corrected
  settlement line §2.3, widened CHECKs in §3 and §6, §6.1 amended to permit the
  one-time table rebuild under amendment 1.3.0, new §6.2 owning migration 003.
- `RISK_MANAGEMENT.md` `1.8.0-LOCKED`: new §2B Liquidity Gate; Gate 3 includes
  `HedgeMargin` read from venue `initial_margin`; Gate 4 is per-underlying and
  counts a perpetual as `±1 × multiplier`; Gate 8 funding drag is frozen but
  reserved (dormant until perpetual execution exists); §4 settlement corrected;
  §5.1 funding is `ROUND_HALF_UP`, hedge-only and booked to the parent; evaluation
  order is now `L-1…L-7 → fees/funding → Gate 1…Gate 7`.
- `MARKET_REGIMES.md` `1.1.0-LOCKED`: per-underlying `MarketView` isolation,
  no cross-underlying percentile pooling, audit key clarified as the ring
  symbol (never an option contract).
- `ARCHITECTURE.md`, `PROJECT_OVERVIEW.md`, `AGENTS.md`,
  `EXECUTION_SPECIFICATION.md`: withdrawn the fixed 08:00 UTC settlement claim
  in favour of the instrument's published expiry, added the Liquidity Gate step
  to proposal resolution, and replaced the BTC/ETH-only schema claim with the
  Annex A register. `DECISIONS.md`: new ADR-013 recording the amendment.
- `app/db.py`: `MIGRATION_003` plus `universe_widening_needed()`, which checks
  **all four** register tables; migration 003 runs inside one
  `BEGIN IMMEDIATE` transaction and rolls back on failure; `verify_schema`
  fails closed if any register table still rejects the register.
- `app/adapters/delta_client.py`: `_underlying()` now matches the exact asset
  token. The prefix rule filed `ETHFIUSD` as `ETH` (the live database carried
  two ETH perpetuals as a result); `ETHFI`, `ETHBTC` and other prefixes are now
  rejected.
- `tools/ci/sync_schema.py`, `tools/ci/verify.py`,
  `tests/doctrine/test_governance.py`: migration 003 registered, generated and
  verified.

### Fixed

- A concurrently running `app.main` daemon applied an early, non-transactional
  draft of migration 003 and stopped between the `positions` and
  `market_candles` rebuilds, leaving `positions_003` behind and two of four
  tables widened. The daemon was stopped, the database was repaired in place
  (957 instruments and 4,032 candles preserved, `PRAGMA integrity_check` ok),
  and the guard was widened so a partial application can never again be
  mistaken for a finished migration. The migration is now single-transaction.

### Not done (deliberate)

- Perpetual **execution** and funding accrual are authorised but not yet wired:
  `matcher` still accepts only CALL/PUT legs, so no perp hedge can dispatch.
  This is Phase 6 work and is not implied by the amendment.
- No altcoin option chain exists on this venue, so the option universe remains
  BTC and ETH; SOL and XRP are registered for future hedge use only.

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

---

## 2026-11-20 — ENGINE 3.0: MULTI-VENUE, MULTI-CURRENCY, OPPORTUNITY AND EVIDENCE

Owner amendment **3.0.0**. Paper-only throughout; no live order route.

- **Venues:** new read-only Binance spot (813 verified USDT pairs) and USDⓈ-M
  futures (562, including dated contracts) adapters, alongside Delta. Venue
  registry, namespaced symbols, exchange-qualified capability matrix, dynamic
  `universe_assets`, exchange health. 28-symbol watchlist across three venues.
- **Schema:** migration 003 rebuilt the register for exchange/FUTURE/dynamic
  assets; migration 004 added wallet, learning, opportunity and health tables;
  migration 005 widened the append-only event tables beyond four assets.
- **Wallet:** INR/USDT/USD/crypto per-exchange atomic balances, append-only
  ledger, internal transfers, exact USDT↔INR conversion, consolidated INR
  valuation. Delta INR spot is converted at the statutory rate for paper
  routing.
- **Opportunity:** cross-instrument assurance ranking by confidence/expected R;
  opportunity provenance rows; one ranked universe cycle per closed bar.
- **Learning:** `combination_outcomes` and `strategy_instrument_stats` by
  strategy×instrument×direction×regime×timeframe×exchange; evidence-gated
  promotion with sample/day/OOS/multiple-comparison tests.
- **Execution:** partial fills with pro-rata multi-leg scaling; perpetual/
  futures liquidation simulation before the stop; liquidation fee; venue margin
  metadata.
- **Backlog:** INR spot routing, partial fills, max-OI strike anchoring
  (STRAT-08/11), explicit DTE windows (STRAT-14), BSM bound tests and
  liquidation simulation addressed. `NOT DONE` items are listed in the final
  report.
- **Tests:** Binance adapter, wallet, pricing, multi-venue discovery, partial
  fills, liquidation and learning.

### Not done

The full 24-hour 50-entry market observation is not claimed. Some venue/product
classes (e.g. non-USDT cross pairs) remain outside the authorised watchlist.

---

## 2026-11-20 — ENGINE 3.0.1: PERSISTENCE, DYNAMIC UNIVERSE AND QUOTES

- Fixed the zero-instrument runtime: per-row savepoints, append-only
  `instrument_rejections`, `discovery_runs`, non-silent errors, post-persistence
  health.
- Added USDC/FDUSD quote support (migration 006); dated futures now parse.
- Persisted 2,360 instruments (Delta 1,038; Binance Spot 785; Binance Futures
  537); 52 tick-invalid products individually rejected.
- Replaced the fixed 28-symbol watchlist with a ranked dynamic selection (up to
  80 symbols, per-exchange/class quotas, open-position retention, 5-minute
  refresh).
- Per-instrument ranked dispatch; readiness no longer lets one instrument block
  the cycle.
- Binance HTTP retry/backoff/429 handling and exchange circuit breaker.
- Wallet cash becomes the portfolio cash source when seeded; legacy account is
  retained as a mirror.
- Corrected profit factor using separate gross win/loss outcomes; added
  reporting endpoint.

## 2026-11-20 — 3.0.2 RUNTIME FOLLOW-UP: PER-INSTRUMENT FRESHNESS AND ORACLE REPAIR
- Each closed-bar cycle now carries only the triggering instrument's fresh view, assessment and regime. Stale instruments are no longer re-evaluated on every other instrument's cycle, removing the large duplicate signal/rejection flood.
- Candidate oracle construction refreshes only the affected public ticker and no longer performs open-interest calls on every ticker sweep, preventing the 5-second oracle age veto that blocked otherwise authorized candidates.
- Runtime evidence before this follow-up: 2 Binance spot entries and 2 closed losses; after filtering, per-instrument cycles remain independent and duplicate signal keys still suppress repeats.

## 2026-11-20 — OPERATIONAL EVIDENCE FOR ITEMS 4–7
- Candidate/rejection throughput verified against the live 6262 runtime: 2,673 persisted instruments; 415 assessments at the snapshot bar; 197 constructed candidates; 29 paper entries; 13 closed; 16 open; candidate-to-entry conversion 14.43%.
- Rejection evidence at scale: 39,400 contract-selection rejects, 885 Sentinel rejects and 607 stale-snapshot rejects. These are recorded in `pipeline_funnel`, not hidden.
- USDC/FDUSD spot paper entries and exits now have deterministic coverage in `tests/unit/test_engine3.py`.
- `learning.snapshot` now exposes gross win/loss, average win/loss and per-combination promotion eligibility; profit factor is calculated from separate gross win/loss amounts.
- Promotion evidence: all live combinations remain `INSUFFICIENT_SAMPLE`; no unproven combination is promoted.

## 2026-11-20 — NATIVE INR SPOT ACCOUNTING
- Added native paise-denominated INR spot entry/exit in `app/engine/direct.py`: INR notional, fees, GST, TDS, wallet debit/credit, Indian-rate P&L conversion for scorecard/learning, and INR-settled positions.
- Added `instrument_class=SPOT`, `settlement_currency=INR` resolution in `app/engine/pipeline.py`; INR prices remain paise instead of being converted to USDT before execution.
- Added INR position handling to `app/engine/position_manager.py` (paise quotes, stop/target, time exits) and INR inventory valuation to `app/engine/bootstrap.py`.
- Added `wallet.reconciliation` and automatic account-mirror synchronization; the legacy `account_balances` mirror now equals wallet cash in USDT-equivalent micro-units.
- Acceptance test covers INR-funded entry, exit, score, wallet/account reconciliation and restart.
- Known limitation: `orders` still stores INR fill prices in its legacy micro columns; positions and wallet are exact paise records.

## 2026-11-20 — 10-LAKH INR PAPER ALLOCATION AND NATIVE INR ROUTING
- Seed a one-time 10,00,000 INR (100,000,000 paise) paper allocation on Delta, recorded as `INITIAL_INR_ALLOCATION` in the append-only wallet ledger. It is fake paper capital, not a deposit.
- INR allocation is idempotent and included in capital reconciliation; the legacy account mirror is synchronized to the full wallet cash valuation at boot.
- Bullish Delta strategies STRAT-01/STRAT-12 now prefer native INR spot when an INR pair is available, so the INR path can actually be exercised instead of always being shadowed by a liquid option/perpetual.
- Reconciliation now checks wallet-vs-ledger, wallet-vs-account, realised score vs closed-position P&L, open-position marks, NAV identity and duplicate scores.

## 2026-11-20 — EXIT-PLAN CORRECTION AND WARM-UP HEALTH
- Stop and target prices for direct instruments are now anchored to the actual depth-aware fill, not only the pre-trade mark. Depth slippage can no longer place a long target below its fill (which caused false `PROFIT_TARGET` exits at a loss).
- Telemetry warm-up now reports the primary execution underlyings rather than every dynamically discovered symbol still hydrating in the background.
- Added a regression test for slippage-anchored exit plans.

## 2026-11-20 — FULL RECONCILIATION, INR ROUTING AND QUIET HYDRATION
- Wallet reconciliation now values open option legs from the live underlying index (intrinsic) exactly as the position manager does, includes entry GST, accounts for TDS reserves and open funding, and attains an exact NAV identity on the live paper portfolio.
- Native INR spot routing now keeps a separate `SPOT_INR` bucket, so a USD pair listed first can no longer shadow `BTC_INR`/`ETH_INR`/`SOL_INR`/`XRP_INR`.
- Open option positions are no longer hydrated as if they had 5-minute candles; only candle-bearing instruments enter the ring. This removes the repeated “hydration incomplete” REST retry storm.
- Hydration is capped at four symbols per sweep and a symbol that fails twice is parked for its venue retry window (60s primary, 300s venue, 30min dynamic). One warning is logged per failure streak.
- Added tests for full NAV/TDS/option-mark reconciliation, INR-vs-USD spot routing, option-position universe filtering and hydration backoff.

## 2026-11-20 — CHEAP FAIL-CLOSED SECOND LAUNCH
- Port 6262 is probed before database boot, worker start or candle hydration. A second launch now exits immediately with code 3 instead of initialising the engine, hydrating symbols and competing with the live server.
- Recorded the live quieting result: the option-hydration storm dropped steady CPU from roughly 90% to roughly 5% on the same portfolio.
- A second launch now writes one explanatory line, not a traceback.

## 2026-11-20 — WALLET RECONCILIATION VISIBILITY AND SCOPED L2 FEED
- Dashboard now shows the full wallet reconciliation (NAV, expected NAV, difference, TDS reserve, open costs, funding, missing marks, duplicate scores and ledger issues), every paper wallet including the INR allocation, and the append-only wallet ledger.
- Native INR positions display their exact paise entry price and an `INR` class badge instead of a missing micro-USDT price.
- System tab shows public feed subscriptions per channel: broad ticker/candle scope and the narrower L2 execution scope.
- Delta WebSocket subscriptions can now carry a per-channel symbol set. L2 is limited to primary underlyings, open positions and native INR pairs; ticker and closed-bar candles stay broad. Candidate entries use the existing ticker quote fallback (best bid/ask plus size), and held positions keep live depth.
