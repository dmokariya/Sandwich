# SANDWICH — BACKUP AND RECOVERY

**Document ID:** `DOC-SW-BAK-001`  
**Version:** `1.0.0`  
**Status:** `ACTIVE — SCAFFOLD`

Canonical rules: `~/Dashboard/TradingBackups/BACKUP-RULES.md`.

---

## 1. DESTINATION

```text
~/Dashboard/TradingBackups/Sandwich/
```

The destination is outside the repository and is never tracked by git. Override
it only for a deliberate restore drill, using `BACKUP_DIR` or
`--destination`.

---

## 2. WHAT AN ARCHIVE CONTAINS

One zip per run:

```text
Sandwich-backup-YYYYMMDD-HHMMSS.zip
Sandwich-backup-YYYYMMDD-HHMMSS.zip.sha256
SHA256SUMS
```

Inside the zip:

- `sandwich.db` — consistent SQLite snapshot;
- `protected.manifest.json` — public governance hashes.

It never contains `.env`, credentials, loose files, WAL/SHM files or previous
archives. Only archives, `.sha256` sidecars, `SHA256SUMS` and restore notes live
in the destination.

---

## 3. CREATE

```bash
make backup
```

The pipeline:

1. `PRAGMA wal_checkpoint(TRUNCATE)` flushes WAL and SHM content into the main
   database file.
2. `Connection.backup` produces a consistent snapshot in a temporary directory.
3. `PRAGMA integrity_check` and required-table checks must pass.
4. The zip is written to a temporary file and atomically renamed.
5. SHA-256 is written to a sidecar, appended to `SHA256SUMS`, and registered in
   the `backups` table.
6. Retention keeps the 10 newest archives plus one per calendar month, and never
   deletes the newest verified archive.

A failure at any verification step aborts the run and leaves the previous
archives untouched.

---

## 4. VERIFY

```bash
cd ~/Dashboard/TradingBackups/Sandwich
shasum -a 256 -c SHA256SUMS
unzip -t Sandwich-backup-YYYYMMDD-HHMMSS.zip
unzip -l Sandwich-backup-YYYYMMDD-HHMMSS.zip
```

`unzip -l` must show `sandwich.db` and `protected.manifest.json`. If `.env`
appears, treat the archive as compromised and delete it.

---

## 5. RESTORE

Restore to a **new** path first; never overwrite the live database in place.

```bash
cd ~/Documents/Apps/Sandwich
python3 - <<'PY'
from pathlib import Path
from app.backup import restore

archive = Path.home() / "Dashboard/TradingBackups/Sandwich/Sandwich-backup-YYYYMMDD-HHMMSS.zip"
target = Path("data/sandwich-restored.db")
print(restore(archive, target))
PY
```

`restore()` deletes stale `-wal` and `-shm` files, extracts the database, runs
the integrity and schema checks, and only then replaces the target atomically.

To promote a verified restore, stop the server, move the live file aside, copy
the restored file into `data/sandwich.db`, and start the server. The database
returns in `POWER_OFF` because that is the seeded state and the live-state row is
part of the snapshot.

---

## 6. RETENTION

- The 10 newest archives plus one per calendar month.
- The newest `VERIFIED_OK` archive is always kept.
- Nothing is pruned until at least one verified archive exists.
- Failed verification is never recorded as a good backup.
- Pruning removes the zip, its sidecar and its register row together; `SHA256SUMS`
  keeps the surviving lines.

---

## 7. DRILL CHECKLIST

- [ ] `make backup` prints `verification: PASS`.
- [ ] `shasum -a 256 -c` passes.
- [ ] `unzip -l` lists no `.env`.
- [ ] A restore to `data/sandwich-restored.db` prints `PASS`.
- [ ] The restored database opens with WAL and `synchronous = FULL`.
- [ ] The live database was not touched during the drill.
