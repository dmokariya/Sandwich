# SANDWICH

Sandwich is a clean, independent local application scaffold. It keeps the
proven, domain-agnostic infrastructure from an earlier harness: the SQLite
persistence contract, the PowerGate state machine, the governance gates and the
checksummed backup pipeline.

The domain layer is intentionally empty. No pricing formulas, execution maths or
asset-specific rules live here yet.

- **Runtime:** stdlib Python 3.9+, local only
- **Address:** `http://localhost:6262` (`127.0.0.1:6262`, fixed)
- **Database:** SQLite, WAL mode, `synchronous = FULL`
- **Backups:** `~/Dashboard/TradingBackups/Sandwich/`
- **Mode:** `SCAFFOLD_ONLY`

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
| Domain execution logic | — | Deliberately absent |

---

## DOCUMENTATION

Start with `PROJECT_OVERVIEW.md`, then `SANDWICH_CONSTITUTION.md`,
`ARCHITECTURE.md`, `DECISIONS.md` and `OPEN_QUESTIONS.md`. Operational detail
lives in `DEVELOPMENT_GUIDE.md`, `DATABASE_SCHEMA.md`,
`BACKUP_AND_RECOVERY.md` and `BACKUP.md`. Every root specification is mirrored
byte-identically under `docs/`; `make verify` fails on drift.

---

## BACKUP

Canonical rules live in `~/Dashboard/TradingBackups/BACKUP-RULES.md`. This
project uses one checksummed zip per run in
`~/Dashboard/TradingBackups/Sandwich/`, never loose files and never `.env`.
See `BACKUP.md` for the exact command and `BACKUP_AND_RECOVERY.md` for the full
restore procedure.
