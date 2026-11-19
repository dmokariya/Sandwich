# SANDWICH — AGENT RULES

These rules apply to every agent working in this repository.

## 1. IDENTITY AND PORT

- The application is **Sandwich** everywhere. Use `Sandwich` in prose,
  `sandwich` for paths, packages and database names, `SANDWICH` for constants.
- The only permitted listening address is `127.0.0.1:6262`. `APP_PORT` must be
  `6262`; `app/config.py` refuses any other value and the server never falls
  back when the port is busy.
- Do not introduce another web framework or a second server process.

## 2. CRYPTO SCOPE AND SCAFFOLD BOUNDARY

- Venue: **Delta Exchange India** only. Public read-only REST
  `https://api.india.delta.exchange` and WebSocket
  `wss://socket.india.delta.exchange`.
- Never add private execution, order submission, deposit, withdrawal or transfer
  endpoints, or any API key with trading privileges. The adapter is allowlist-only:
  public routes and public WebSocket channels, nothing else.
- The authorized Phase 2 Step 2 module is the public, read-only adapter at
  `app/adapters/delta_client.py`. It must not sign requests, use API keys, or
  touch private routes.
- The authorized Phase 2 Step 3 surface is `POST /api/power/state`, loopback-only,
  `source=POWERSTATION`, validated through the same State Sentinel.
- The authorized Phase 3.1 module is `app/domain/regimes.py`, implementing the
  frozen G0–G7 waterfall exactly.
- The authorized Phase 3.2 module is `app/domain/strategies.py`: the frozen
  twenty-contract register with bounded `L_max` and `R_plan`/`R_contract`
  validation.
- The authorized Phase 3.3 module is `app/domain/sentinel.py`: the air-gapped
  seven-gate Layer 4 Sentinel and append-only `risk_events` audit wrapper.
- The authorized Phase 4.1 module is `app/engine/scorecard.py`: post-cost
  R-multiple classification (WIN `>= +0.35`, SCRATCH `[-0.10, +0.35)`, LOSS
  `< -0.10`), atomic 10-step score updates and observational Welford/LCB
  diagnostics.
- The authorized Phase 4.2 module is `app/engine/matcher.py`: depth-aware
  synthetic fills from the public WebSocket `l2_updates` book (ticker quote
  fallback when depth is absent), atomic order/position writes and fee/TDS
  tracking.
- The authorized Phase 4.3 module is `app/engine/horology.py`: family holding
  horizons, expiry-buffer exits and calendar front-leg checks.
- The authorized Phase 4.4 modules are `app/engine/pipeline.py` (50-trade
  ceiling, structural eligibility, Sentinel interception and matcher handoff)
  and its structural resolver. Statistical metrics never order or gate
  dispatch. Ticker Greeks/IV and variant directions must be supplied or derived
  from the frozen trigger set; missing inputs are skipped, not invented.
- The authorized Phase 4.5 modules are `app/domain/signals.py` (independent
  synchronized closed-bar `MarketView` instances per underlying and their
  Decimal indicators) and `app/domain/triggers.py` (the frozen twenty technical
  trigger sets). A candidate requires both a trigger match for its own
  underlying and the frozen structural contract.
- Warm-up hydration is public REST only: seven calendar days of BTC/ETH
  five-minute candles on POWER_ON, filled to the 2,016-bar cap, retried on the
  next sweep and fail-closed. Boot seeds the 10,000 USDT paper account before
  any worker starts. No API key, private header or authenticated endpoint is
  permitted.
- The authorized Phase 5.1 module is `app/orchestrator.py`: lifecycle-gated feed,
  candle ring, regime dispatch and horology sweep. Workers must be registered in
  `ResourceRegistry` and torn down in `POWER_OFF`. Do not cut over port 6262
  until Step 5.4.
- The authorized Phase 5.2 assets are `app/static/favicon.svg`,
  `app/static/logo.svg` and `app/static/style.css`. They are self-contained and
  contain no scripts, CDN imports or external font payloads.
- The authorized Phase 5.3 surface is `app/templates/index.html`,
  `app/static/app.js` and the read-only `Context` endpoints in `app/web.py`.
  The dashboard may only display genuine engine state; it must not fabricate
  ticks, chains or positions, and it adds no polling loop.
- The authorized Phase 5.4 surface is `app/engine/bootstrap.py`, the live
  normalization paths in `app/adapters/delta_client.py`, the lifecycle wiring in
  `app/main.py` and `app/web.py`, and `tests/smoke/`.
- The authorized Phase 7.0 surface (owner amendment 3.0.0) adds
  `app/domain/venues.py`, `app/domain/wallet.py`, `app/adapters/binance_client.py`,
  `app/engine/learning.py`, the multi-venue paths in `app/orchestrator.py`,
  `app/engine/pipeline.py`, `app/engine/matcher.py`, `app/engine/direct.py` and
  the wallet/learning/opportunity endpoints in `app/web.py`. Public read-only
  venues are Delta Exchange India and Binance spot/USDⓈ-M futures. No private
  endpoint, credential or live order route is permitted.
- The authorized Phase 6.0 surface (owner amendment 2.0.0) is
  `app/domain/intelligence.py` (directional assessment),
  `app/domain/venue.py` (discovery and capability matrix),
  `app/engine/direct.py` (perpetual and spot paper execution),
  `app/engine/position_manager.py` (automatic exits),
  `app/engine/funnel.py` (persisted rejection counters), the class-aware paths
  in `app/engine/pipeline.py` and `app/orchestrator.py`, and
  `tests/fixtures/venue_capabilities_2026-11-20.json`. Instrument classes are
  `OPTION`, `PERP` and `SPOT`; XAUT remains outside the register. The paper account seeds
  exactly 10,000 USDT once; oracle inputs come only from the public feed; the
  statutory INR rate is read from `system_config` with the frozen 88.50
  fallback. No external FX call is permitted.
- Do not add ingestion workers, strategy, scoring, execution or fee code
  without an explicit owner decision recorded in `CHANGELOG.md`.
- Trading is continuous 24/7. The synthetic accounting epoch is 00:00 UTC;
  option settlement is the instrument's published expiry (BTC/ETH 12:00 UTC /
  17:30 IST at ratification); perpetual funding is 00:00/08:00/16:00 UTC.
  Multi-day holds are permitted; expired options must settle.
- Never reintroduce legacy venue vocabulary into tracked files.
- Do not add background threads, timers, pollers or client-side polling loops.
  `POWER_OFF` must remain zero-CPU idle with zero open sockets.
- Money is integer atomic units: `*_paise` (INR), `*_micro_usdt` (USDT),
  `*_satoshi` (BTC base quantity). Floating-point money is prohibited.
- Sizing is locked at one baseline contract per parent trade. Layer 3
  diagnostics cannot change size.
- The daily hunting ceiling is 50 paper trades; it is never a quota and never
  overrides Layer 4.

## 3. STATE MACHINE

- States are exactly `POWER_OFF`, `POWER_ON`, `AUTOTRADER_RUNNING`,
  `TAKE_BREAK`.
- `POWER_OFF` is forbidden while any row in `positions` has
  `status <> 'CLOSED'`. The rule exists in `app/state.py` and in a database
  trigger; never weaken either copy.
- Transitions are audited in `constitutional_audit_log`.
- PowerStation control uses only `POST /api/power/state`; it must call the same
  State Sentinel path and never bypass the power guard.
- On `POWER_OFF`, registered resources are torn down before the response; the
  registry must not leave a socket, poller or worker alive.

## 4. GOVERNANCE

- Frozen documents are pinned by SHA-256 in `protected.manifest.json`. Boot
  fails closed on hash drift. Change a frozen document only by an explicit owner
  amendment, then run `make pin` and commit the manifest change.
- Root specifications and `docs/` mirrors must be byte-identical. After editing
  a root `.md`, run `make docs`.
- The math is frozen in `LEARNING_ENGINE.md`, `RISK_MANAGEMENT.md` and
  `MARKET_REGIMES.md`; do not restate or override it in code.
- The database DDL lives only in `DATABASE_SCHEMA.md`. `001_schema.sql` is frozen;
  the additive `002_crypto_ledger.sql` is generated from §6. Run `make schema`
  after a reviewed schema change. Never hand-edit a migration.
- Run `make verify` before claiming work is complete.

## 5. SECRETS AND DATA

- `.env` is gitignored and must never be committed, logged or archived. Use
  `app/redaction.py` for anything that could carry a credential.
- Never commit databases, WAL/SHM files, archives or local data.
- Backups go only to `~/Dashboard/TradingBackups/Sandwich/`, one checksummed zip
  per run.
- Canonical backup rules: `~/Dashboard/TradingBackups/BACKUP-RULES.md`.
- Project command: `make backup` (or `bash scripts/backup.sh`); details:
  `BACKUP.md`.

## 6. CHANGE DISCIPLINE

- Keep changes small and consistent with the surrounding code.
- Add or update tests with every behavioural change.
- Record notable changes in `CHANGELOG.md`.
- If a decision is ambiguous or expensive to undo, stop and ask the owner.
