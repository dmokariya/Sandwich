# SANDWICH

Sandwich is a deterministic local paper-execution engine for crypto derivatives
on Delta Exchange India. The governance baseline fixes the venue, 24/7 lifecycle,
twenty BTC/ETH strategy contracts, six-regime waterfall, fee/funding model, risk
sentinel and multi-asset integer ledger. The runtime still contains no domain
implementation: the specifications are frozen in documentation, while public
ingestion, execution and scoring remain Phase 2 work.

- **Runtime:** scaffold on Python 3.9+; Phase 2 target Python 3.11+ (ADR-001)
- **Address:** `http://localhost:6262` (`127.0.0.1:6262`, fixed)
- **Venue:** Delta Exchange India, public read-only REST/WebSocket data
- **Database:** SQLite, WAL mode, `synchronous = FULL`, paise/micro-USDT/satoshi integers
- **Backups:** `~/Dashboard/TradingBackups/Sandwich/`
- **Mode:** `PAPER_ONLY` / documentation freeze `0.3.0-INIT`
- **Lifecycle on this Mac:** PowerStation (`com.sandwich.server`) may only start
  and stop the process; it never changes `POWER_ON`/`POWER_OFF` and calls no
  endpoint inside Sandwich

---

## QUICK START

```bash
cp .env.example .env          # optional; defaults already point at 6262
make verify                   # doctrine gates
make test                     # unit + doctrine + smoke tests
make run                      # http://127.0.0.1:6262
```

Health check:

```bash
curl -s http://127.0.0.1:6262/api/health
```

One verified backup:

```bash
make backup
```

---

## WHAT IS INCLUDED

| Area | Location | State |
|---|---|---|
| Loopback server, fixed port | `app/main.py`, `app/web.py` | Implemented |
| PowerGate state machine | `app/state.py` | Implemented |
| SQLite WAL + FULL harness | `app/db.py`, `db/` | Implemented |
| Protected-document hashing | `app/integrity.py`, `protected.manifest.json` | Implemented |
| Secret redaction | `app/redaction.py` | Implemented |
| Backup / restore / prune | `app/backup.py`, `tools/backup.py` | Implemented |
| CI doctrine gates | `tools/ci/verify.py` | Implemented |
| Read-only Delta REST/WS adapter | `app/adapters/delta_client.py` | Implemented (Step 2) |
| PowerStation state webhook | `POST /api/power/state` | Implemented (Step 3) |
| G0–G7 regime classifier | `app/domain/regimes.py` | Implemented (Phase 3.1) |
| 20 bounded option contracts | `app/domain/strategies.py` | Implemented (Phase 3.2) |
| Layer 4 risk Sentinel | `app/domain/sentinel.py` | Implemented (Phase 3.3) |
| Experience scorecard | `app/engine/scorecard.py` | Implemented (Phase 4.1) |
| Synthetic paper matcher | `app/engine/matcher.py` | Implemented (Phase 4.2) |
| Session horology | `app/engine/horology.py` | Implemented (Phase 4.3) |
| Candidate dispatch pipeline | `app/engine/pipeline.py` | Implemented (Phase 4.4) |
| Live orchestration | `app/orchestrator.py` | Implemented (Phase 5.1) |
| Visual identity assets | `app/static/*.svg`, `style.css` | Implemented (Phase 5.2) |
| Reactive dashboard | `app/templates/index.html`, `app/static/app.js` | Implemented (Phase 5.3) |
| Live bootstrap and cutover | `app/engine/bootstrap.py`, `app/main.py`, `tests/smoke/` | Implemented (Phase 5.4) |
| Domain execution logic | — | Deliberately absent |

---

## DOCUMENTATION

Start with `SANDWICH_CONSTITUTION.md` (`1.0.0-LOCKED`), then
`PROJECT_OVERVIEW.md`, `LEARNING_ENGINE.md`, `RISK_MANAGEMENT.md`,
`MARKET_REGIMES.md`, `ARCHITECTURE.md`, `DECISIONS.md` and
`OPEN_QUESTIONS.md`. Operational detail lives in `DEVELOPMENT_GUIDE.md`,
`DATABASE_SCHEMA.md`, `BACKUP_AND_RECOVERY.md` and `BACKUP.md`. Every root
specification is mirrored byte-identically under `docs/`; `make verify` fails on
drift.

---

## BACKUP

Canonical rules live in `~/Dashboard/TradingBackups/BACKUP-RULES.md`. This
project uses one checksummed zip per run in
`~/Dashboard/TradingBackups/Sandwich/`, never loose files and never `.env`.
See `BACKUP.md` for the exact command and `BACKUP_AND_RECOVERY.md` for the full
restore procedure.

---

## Active engine (amendment 2.0.0)

Sandwich now evaluates `BTCUSD`, `ETHUSD`, `SOLUSD` and `XRPUSD` independently,
publishes a directional assessment for every closed five-minute bar, selects an
option, perpetual or spot paper expression, and manages every open position with
executable stop/target/trail/time/expiry exits. Capacity is 20 concurrent
parents, bounded by the eleven Sentinel gates and a 50-entry IST-day objective.
See `INSTRUMENT_UNIVERSE.md`, `DATA_INTEGRITY.md`, `RISK_MANAGEMENT.md` §2C–2D
and `EXECUTION_SPECIFICATION.md`.

Read-only dashboard endpoints: `/api/dashboard`, `/api/intelligence`,
`/api/telemetry/status`. Control remains `POST /api/power/state` (loopback,
`source=POWERSTATION`) and `POST /api/state` (loopback same-origin).

---

## Engine 3.0 (multi-venue)

Public read-only adapters cover Delta Exchange India, Binance Spot and Binance
USDⓈ-M Futures. The engine discovers instruments, hydrates a 28-symbol
five-minute watchlist, ranks opportunities across the universe, executes paper
options/perpetuals/futures/USDT-equivalent spot, and maintains an internal
INR/USDT/USD/crypto wallet. See `INSTRUMENT_UNIVERSE.md`, `DATA_INTEGRITY.md`,
`RISK_MANAGEMENT.md` §2E and `LEARNING_ENGINE.md`.
