# SANDWICH — DEVELOPMENT GUIDE

**Document ID:** `DOC-SW-DEV-001`  
**Version:** `3.0.0-LOCKED`  
**Status:** `ACTIVE — DELTA INDIA CRYPTO DOCUMENTATION FREEZE`

---

## 1. PREREQUISITES

- Phase 1 scaffold: Python 3.9 or newer, stdlib only.
- Phase 2 target: Python 3.11+ with asyncio and a single SQLite writer (ADR-001).
- SQLite 3.35+ (bundled with Python 3.9+).
- macOS, Linux or Windows WSL2.

No virtual environment is required, but one is fine.

---

## 1.1 CRYPTO DOMAIN

- Venue: **Delta Exchange India** only.
- Public REST: `https://api.india.delta.exchange`.
- Public WebSocket: `wss://socket.india.delta.exchange`.
- Instruments: BTC/ETH calls, puts and perpetuals (perps only for reference or
  delta hedge).
- Trading is 24/7. Synthetic accounting epoch 00:00 UTC; option settlement
  08:00 UTC; funding 00:00/08:00/16:00 UTC. Multi-day holds are permitted.
- Money is integer: `_paise` (INR), `_micro_usdt` (USDT), `_satoshi` (BTC base).
- No private execution, deposit, withdrawal or trading-key path may exist.

---

## 2. SETUP

```bash
cd ~/Documents/Apps/Sandwich
cp .env.example .env      # optional; defaults are already correct
make verify
make test
make run
```

`make run` starts the server at `http://127.0.0.1:6262`.

Health:

```bash
curl -s http://127.0.0.1:6262/api/health
```

---

## 3. PORT 6262 — HARD RULE

Sandwich binds exactly `127.0.0.1:6262`.

- `APP_PORT` must be `6262`. Any other value raises `ConfigError` before the
  server starts.
- If 6262 is busy, Sandwich exits. It never selects a fallback port.
- The dashboard, API, smoke tests and any future callback must all use 6262.

Inspect the port:

```bash
lsof -nP -iTCP:6262 -sTCP:LISTEN
```

If another process owns it, stop that process. Do not change the port.

---

## 4. MAKE TARGETS

| Target | Effect |
|---|---|
| `make verify` | Run every doctrine gate. Release-blocking. |
| `make test` | Run unit, doctrine and integration tests. |
| `make schema` | Regenerate `001` and the additive `002` migration from the schema document. `001` is frozen. |
| `make docs` | Copy root specifications into `docs/` byte-identically. |
| `make pin` | Re-pin frozen documents after an approved amendment. |
| `make run` | Start the local server. |
| `make backup` | Write one verified archive to the isolated destination. |
| `make smoke` | Run only the port-6262 integration smoke test. |
| `make logs` | Read the durable operational log (filters below). |

`make all` runs `verify` then `test`.

---

## 4.1 FROZEN MATH DOCUMENTS

The binding quantitative specifications are:

- `LEARNING_ENGINE.md` — Layers 1–3, 120 buckets, +10/−5, R-multiples, Welford.
- `RISK_MANAGEMENT.md` — Layer 4, seven gates, fees, funding, holding horizons.
- `MARKET_REGIMES.md` — six regimes and G0–G7 waterfall.

Do not restate or override these formulas in code.

---

## 5. DOCUMENT DISCIPLINE

1. Edit the **root** specification, never the `docs/` copy.
2. Run `make docs` to refresh the mirror.
3. If the document is frozen, run `make pin` and commit the manifest change.
4. Edit only the SQL block in `DATABASE_SCHEMA.md`, then run `make schema`.
5. Run `make verify`; it fails on mirror drift, hash drift, schema drift,
   identity residue, domain residue, background work, port drift or secret leaks.

---

## 6. TESTS

```bash
make test
python3 -m unittest tests.unit.test_state -v
python3 -m unittest tests.doctrine.test_governance -v
python3 -m unittest tests.integration.test_smoke -v
```

- `tests/unit` — config, boot, pragmas, state transitions, redaction, backup.
- `tests/doctrine` — manifests, mirrors, schema, identity, zero-CPU, port pin.
- `tests/integration` — live HTTP smoke test on 6262. It skips if the port is
  already owned by a running instance.

---

## 7. TROUBLESHOOTING

| Symptom | Cause | Action |
|---|---|---|
| `APP_PORT must be 6262` | `.env` or shell overrides the port | Set `APP_PORT=6262` |
| `port 6262 is busy` | Another instance is running | Find it with `lsof`, stop it |
| `protected document integrity failed` | Frozen document edited | Review, then `make pin` |
| `mirror drift` | Root document changed without sync | `make docs` |
| `001_schema.sql is stale` | SQL block changed | `make schema` |
| Boot rejects a financial column | Not integer `*_paise` | Fix the schema |

---

## 8. BACKUPS

See `BACKUP.md` for the exact command and `BACKUP_AND_RECOVERY.md` for restore.
Destination: `~/Dashboard/TradingBackups/Sandwich/`.

---

## 9. OPERATIONAL LOGS

Every runtime event is written in two places:

- `system_logs` in `data/sandwich.db` — level (`DEBUG`…`CRITICAL`), subsystem,
  message, JSON metadata and a stored traceback for exceptions.
- `logs/sandwich.log` — rotating file (5 MB, five retained), redacted with the
  same `app/redaction.py` rules as the database rows.

Runtime code should log through `app.logbook`. Use `LogBook` when a shared
SQLite connection is available and `logbook.log_exception()` for file-only
fallbacks inside atomic transactions. Never use a bare `except: pass` for an
error that could hide a defect. Background `LogBook` instances collapse
identical failures inside a 60-second window into one row carrying
`repeat_count`; foreground errors are recorded every time.

### Reading the log

```bash
make logs                                   # newest 100 rows
python3 tools/logs.py --level ERROR --tracebacks
python3 tools/logs.py --subsystem feed --contains ticker
python3 tools/logs.py --since-id 480 --limit 500
curl -s 'http://127.0.0.1:6262/api/logs?level=WARNING&subsystem=sweep&limit=100'
```

`/api/logs` accepts `level` (minimum severity), `subsystem`, `contains`,
`limit` (1–1000) and `since_id`. Rows are newest-first and include the parsed
`metadata` object, so a failure can be traced without opening SQLite directly.

### Subsystems

| Subsystem | Covers |
|---|---|
| `boot` | Startup, integrity refusal, auto-start recovery, shutdown |
| `feed` | Public WebSocket loop, stop/close failures, reconnects |
| `sweep` | 30-second lifecycle sweep steps |
| `discovery` | Venue instrument refresh and persistence |
| `hydration` | Seven-day candle warm-up |
| `tickers` | Ticker and open-position quote refresh |
| `dispatch` | Candidate cycles and unavailable oracle/portfolio |
| `horology` | Funding, automatic exits and settlement |
| `positions` | Per-parent automatic-exit failures |
| `learning` | Outcome recording failures |
| `web` | Unhandled request failures and read-only API fallbacks |
| `lifecycle` | Power transitions and worker teardown |

If the log file cannot be written, the SQLite row is still attempted; if the
database is unavailable, the file handler is the fallback. Logging failures
never interrupt trading.

---

## 10. LOG RETENTION

The file log is bounded automatically. `system_logs` is append-only and is not
pruned automatically; archive or trim it deliberately during maintenance, never
from a background worker.
