# SANDWICH — ARCHITECTURE

**Document ID:** `DOC-SW-ARC-001`  
**Version:** `1.0.0`  
**Status:** `ACTIVE — SCAFFOLD`

---

## 1. SHAPE

```text
Sandwich/
├── app/
│   ├── __init__.py
│   ├── main.py              # boot + process entrypoint
│   ├── state.py             # PowerGate state machine
│   ├── db.py                # SQLite WAL + FULL harness
│   ├── config.py            # port/identity enforcement
│   ├── integrity.py         # protected-document hashing
│   ├── redaction.py         # credential masking
│   ├── backup.py            # atomic checksummed archives
│   ├── web.py               # loopback HTTP shell
│   └── static/index.html    # manual-refresh dashboard
├── db/
│   ├── migrations/001_schema.sql   # generated
│   └── seeds/001_reference_data.sql
├── docs/                    # mirrored specifications
├── tests/
│   ├── unit/
│   ├── doctrine/
│   └── integration/
├── tools/
│   ├── backup.py
│   └── ci/
│       ├── sync_schema.py
│       ├── sync_docs.py
│       ├── pin_manifest.py
│       └── verify.py
├── scripts/backup.sh
├── protected.manifest.json
└── Makefile
```

The runtime is a single process: a `ThreadingHTTPServer` on
`127.0.0.1:6262`. Each request is handled in a short-lived daemon thread; when
idle the process blocks on `accept`. There is no scheduler, watchdog, polling
loop or queue.

---

## 2. BOOT SEQUENCE

1. `load_settings()` reads `.env` then the process environment.
   - `APP_HOST` must be loopback.
   - `APP_PORT` must be exactly `6262`.
2. `integrity.check()` verifies every pinned SHA-256 in
   `protected.manifest.json`.
3. `db.initialise()` opens SQLite, applies WAL/`FULL` pragmas, runs the generated
   migration and the idempotent seed, then verifies the schema contract.
4. The integrity verdict is written to `constitutional_audit_log`.
5. A failure at step 2–3 closes the connection and exits. There is no degraded
   boot.
6. `web.build_server()` binds `127.0.0.1:6262`. If the bind fails, the process
   exits with a port-conflict error. It never retries on another port.

On startup the state is reconciled and `shutdown_clean` is set to `0`; a clean
SIGINT/SIGTERM path sets it back to `1`.

---

## 3. POWERGATE

```text
                 ┌──────────────┐
                 │  POWER_OFF   │
                 └──────┬───────┘
                        │ POWER_ON
                        ▼
                 ┌──────────────┐
      ┌─────────►│   POWER_ON   │◄────────┐
      │          └──┬───┬───┬───┘         │
      │             │   │   │             │
      │   AUTOTRADER│   │   │TAKE_BREAK   │
      │    RUNNING  │   │   │             │
      │             ▼   │   ▼             │
      │   ┌──────────────┐ ┌─────────────┐│
      │   │AUTOTRADER_   │ │ TAKE_BREAK  ││
      │   │RUNNING       │ │             ││
      │   └──────┬───────┘ └──────┬──────┘│
      │          │                │       │
      └──────────┴────────────────┴───────┘
                        │ POWER_OFF (only with zero active positions)
                        ▼
                 ┌──────────────┐
                 │  POWER_OFF   │
                 └──────────────┘
```

Edges are explicit in `app/state.py`. The `POWER_OFF` invariant is checked
before the write and again by `trg_power_off_guard` inside SQLite.

`AUTOTRADER_RUNNING` is the only state that could own workers. The scaffold has
none: `background_workers_allowed()` is the structural gate, and
`tools/ci/verify.py` fails if `app/` contains thread, timer, task or polling
constructs.

---

## 4. DATA HARNESS

| Concern | Implementation |
|---|---|
| Journal | `PRAGMA journal_mode = WAL` |
| Durability | `PRAGMA synchronous = FULL` |
| Foreign keys | `PRAGMA foreign_keys = ON` |
| Lock wait | `PRAGMA busy_timeout = 30000` |
| Currency | integer `*_paise`, no `REAL` columns |
| Time | ISO-8601 UTC (`...Z`) |
| Schema source | `DATABASE_SCHEMA.md` only |

`db.verify_schema()` fails boot if a financial column is not integer `*_paise`
or if any `REAL` column exists.

Tables are deliberately generic: `system_state`, `positions`, `ledger_entries`,
`constitutional_audit_log`, `system_logs`, `backups`.

---

## 5. HTTP SURFACE

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/` | Dashboard (no auto-polling) |
| `GET` | `/api/health` | Liveness, identity, port, integrity, state |
| `GET` | `/api/snapshot` | Full read-only snapshot |
| `POST` | `/api/state` | `{"target": "<STATE>"}` |

The server is loopback-only. Request bodies are capped at 4 KiB and must be JSON
objects. Transition refusals return `409`; malformed input returns `400`.

---

## 6. GOVERNANCE TOOLING

| Gate | Checks |
|---|---|
| `make verify` | hashes, mirrors, schema sync, identity scrub, domain purge, zero-CPU scan, port pin, secret scan |
| `make test` | unit, doctrine and integration suites |
| `make schema` | regenerate the migration from the canonical document |
| `make docs` | refresh root-to-`docs/` mirrors |
| `make pin` | re-pin frozen documents after an owner amendment |
| `make backup` | one verified archive in the isolated destination |

The dual-mirror rule is byte equality, not semantic similarity. The credential
filter masks `.env` values and common bearer/API-token shapes in logs, and the
CI gate scans tracked files for live `.env` values.

---

## 7. DELIBERATE ABSENCES

The scaffold contains no instrument master, broker transport, options chain,
strike selection, statutory cost schedule, strategy registry or execution maths.
Those remain pending a separate design stage. `T-DOC-09` fails the build if any
of those modules reappear without an explicit architecture change.
