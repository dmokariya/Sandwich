# SANDWICH — AGENT RULES

These rules apply to every agent working in this repository.

## 1. IDENTITY AND PORT

- The application is **Sandwich** everywhere. Use `Sandwich` in prose,
  `sandwich` for paths, packages and database names, `SANDWICH` for constants.
- The only permitted listening address is `127.0.0.1:6262`. `APP_PORT` must be
  `6262`; `app/config.py` refuses any other value and the server never falls
  back when the port is busy.
- Do not introduce another web framework or a second server process.

## 2. SCAFFOLD BOUNDARY

- This stage is architectural only. Do not add domain execution logic, pricing
  formulas, broker integrations or asset-specific rules without an explicit
  owner decision recorded in `CHANGELOG.md`.
- Do not add background threads, timers, pollers or client-side polling loops.
  `POWER_OFF` must remain zero-CPU idle.
- Financial values are integer atomic units in `*_paise` columns. Floating-point
  money is prohibited.

## 3. STATE MACHINE

- States are exactly `POWER_OFF`, `POWER_ON`, `AUTOTRADER_RUNNING`,
  `TAKE_BREAK`.
- `POWER_OFF` is forbidden while any row in `positions` has
  `status <> 'CLOSED'`. The rule exists in `app/state.py` and in a database
  trigger; never weaken either copy.
- Transitions are audited in `constitutional_audit_log`.

## 4. GOVERNANCE

- Frozen documents are pinned by SHA-256 in `protected.manifest.json`. Boot
  fails closed on hash drift. Change a frozen document only by an explicit owner
  amendment, then run `make pin` and commit the manifest change.
- Root specifications and `docs/` mirrors must be byte-identical. After editing
  a root `.md`, run `make docs`.
- The database DDL lives only in `DATABASE_SCHEMA.md`. After editing it, run
  `make schema`. Never hand-edit `db/migrations/001_schema.sql`.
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
