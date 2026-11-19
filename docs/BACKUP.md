# SANDWICH — BACKUP

Canonical rules: `~/Dashboard/TradingBackups/BACKUP-RULES.md`.

## What is backed up

- The SQLite database after a truncating WAL checkpoint (consistent snapshot).
- `protected.manifest.json` (public governance hashes only).

Never `.env`, credentials, loose files, WAL/SHM or repository data.

## Destination

```text
~/Dashboard/TradingBackups/Sandwich/
```

## Exact command

```bash
cd ~/Documents/Apps/Sandwich
make backup
# or
bash scripts/backup.sh
# or, for a restore drill
bash scripts/backup.sh --destination /tmp/sandwich_backup_drill
```

Each run writes exactly one archive, one `.sha256` sidecar and one line in
`SHA256SUMS`:

```text
Sandwich-backup-YYYYMMDD-HHMMSS.zip
Sandwich-backup-YYYYMMDD-HHMMSS.zip.sha256
SHA256SUMS
```

Retention: the 10 newest archives plus one per calendar month; the newest
verified archive is never deleted.

## Verify

```bash
cd ~/Dashboard/TradingBackups/Sandwich
shasum -a 256 -c SHA256SUMS
unzip -t Sandwich-backup-YYYYMMDD-HHMMSS.zip
```

## Restore

Restore into a copy first, with the server stopped:

```bash
cd ~/Documents/Apps/Sandwich
python3 - <<'PY'
from pathlib import Path
from app.backup import restore

archive = Path.home() / "Dashboard/TradingBackups/Sandwich/Sandwich-backup-YYYYMMDD-HHMMSS.zip"
print(restore(archive, Path("data/sandwich-restored.db")))
PY
```

`PASS` means integrity and required-table checks passed and stale `-wal`/`-shm`
files were purged. Promote only after verification:

```bash
mv data/sandwich.db data/sandwich.db.pre-restore
cp data/sandwich-restored.db data/sandwich.db
```

Full procedure and drill checklist: `BACKUP_AND_RECOVERY.md`.
