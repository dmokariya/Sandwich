# SANDWICH — DOWNSTREAM AMENDMENT DIFFS

**Document ID:** `DOC-SW-DIFF-001`
**Status:** `DRAFT — AWAITING OWNER SIGN-OFF`
**Companion to:** `DOC-SW-CONST-001` amendment draft `1.3.0-LOCKED`
**Evidence:** `DOC-SW-AUDIT-001`
**Date:** 2026-11-19

> Diffs are expressed against the **root** documents. `docs/` is a byte-identical
> mirror and must never be edited directly; `make docs` regenerates it.
> Migrations are generated from `DATABASE_SCHEMA.md`; no hand edit is permitted.

---

## 0. ORDER OF OPERATIONS

1. Owner signs §B (funding variant) and Annex A.
2. Root documents edited: Constitution → Risk → Regimes → Schema.
3. `make docs` (mirror).
4. Code + tests land.
5. `make schema` (regenerate 001/002/003).
6. `make test`, doctrine suite, `make verify` (T-DOC-01 fails until the pin).
7. `make pin`.
8. `make verify` and a live smoke run.

Steps 6–8 must not be reordered. Pinning before the suite hides a regression
behind a green manifest.

---

## 1. `MARKET_REGIMES.md` (v1.0.0 → v1.1.0)

### 1.1 Header

```diff
-**Version:** `1.0.0-LOCKED`
-**Status:** `PERMANENT — CRYPTO OPTIONS FREEZE`
+**Version:** `1.1.0-LOCKED`
+**Status:** `PERMANENT — MULTI-UNDERLYING REGIME ISOLATION`
```

### 1.2 §2 DATA CONTRACT — add per-underlying isolation

```diff
 | Idempotency | Unique `(instrument_symbol, candle_open_at)` |
+| Regime scope | One independent `MarketView` per Annex A underlying |
+| Cross-underlying pooling | Prohibited: no shared percentile, no shared warm-up |
+| Entries | Blocked for an underlying whose own view is `INSUFFICIENT_DATA` |
```

Add after the 2,016-bar paragraph:

```markdown
Each Annex A underlying carries its own five-minute ring, its own 2,016-bar
window and its own 160-bar warm-up. Percentiles, ATR populations and indicator
state are computed per underlying and are never pooled. A missing or short ring
blocks new entries for that underlying only; it does not block another
underlying and it never blocks an exit.
```

Rationale: `app/domain/signals.py` already models one `MarketView` per
underlying, and `regimes` is already a pure function of a bar sequence. The
constraint is isolation, not new mathematics.

### 1.3 §3 INDICATOR PARAMETERS (line 70)

```diff
-Percentile thresholds are computed on BTC/ETH's own seven-day distribution. No
-external volatility index is used.
+Percentile thresholds are computed on each underlying's own seven-day
+distribution. No cross-underlying pooling and no external volatility index is
+used.
```

### 1.4 §7 AUDITABILITY

```diff
-instrument_symbol, candle_open_at, status, regime_id,
+underlying, instrument_symbol, candle_open_at, status, regime_id,
 matched_rule (G0…G7), bars_5m, feed_latency_ms,
 indicators_json, previous_regime_id, transition_flag, evaluated_at
```

Unique key becomes `(underlying, candle_open_at)`. `regime_events` must store the
ring's underlying, not the option symbol, so a regime is never duplicated across
the 4-8 strikes of one chain.

---

## 2. `RISK_MANAGEMENT.md` (v1.0.0 → v1.1.0)

### 2.1 Header

```diff
-**Version:** `1.0.0-LOCKED`
+**Version:** `1.1.0-LOCKED`
```

### 2.2 New §2B — LIQUIDITY GATE (pre-trade selection)

Insert immediately after Gate 7 and before §2A. This is the normative text for
Constitution §4.6.

```markdown
## 2B. LIQUIDITY GATE (PRE-TRADE SELECTION, BEFORE GATE 1)

No candidate reaches Gate 1 unless every leg passes all applicable tests. The
Gate is evaluated from public data at proposal time; an unmeasurable leg is
`VETO`, never `SKIP-AND-DEFAULT`.

| ID | Test | Threshold | Source |
|---|---|---|---|
| L-1 | instrument live and operational, `expiry_at > now + 15 min` | — | `/v2/products` |
| L-2 | two-sided quote, top-of-book size at least the leg quantity | `Q` | `/v2/tickers` |
| L-3 | quoted spread against underlying index | ≤ **5 bps** | `(ask−bid)/index` |
| L-4 | L2 book covers `Q` inside `mid ± 5 bps` | — | `l2_updates` |
| L-5 | expiry turnover and open interest | ≥ **1,000,000 USD** / ≥ **250,000 USD** | `/v2/tickers` |
| L-6 | leg open interest, or 25% of `L_max` notional | ≥ **50,000 USD** (lower of the two) | `/v2/tickers` |
| L-7 | perpetual: turnover, OI, spread, funding | ≥ **5,000,000 USD** / ≥ **1,000,000 USD** / ≤ **5 bps** / `abs(funding_8h) ≤ 0.05%` | `/v2/tickers` |

Rules:

- L-3 is measured against the underlying index, not against the premium. A cheap
  wing is not illiquid merely because its premium is small.
- L-4 forbids the one-level ticker fallback for **selection**. The fallback may
  still price a fill; it may not qualify a contract.
- L-5/L-6 are per expiry and per leg. A liquid ATM strike does not qualify an
  illiquid wing.
- A leg that fails means the parent is skipped; no leg is substituted.
- Thresholds are frozen here and change only by owner amendment to this
  document.

**Evidence.** At the audited front expiry, L-3 + L-6 at 50 k OI retain 47 of 147
BTC legs and 14 of 80 ETH legs — enough for ATM-centred spreads, condors and
calendars, and deliberately not enough for the 30-55 bps wings.
```

### 2.3 Gate 3 — margin utilisation (perps, basis)

```diff
 ProjectedUtilization =
-    (CommittedMargin + CandidateMargin) / WalletEquity
+    (CommittedMargin + CandidateMargin + HedgeMargin) / WalletEquity
 Breach if ProjectedUtilization > 0.80
```

Add:

```markdown
`HedgeMargin` for a permitted perpetual hedge leg is
`notional × initial_margin` using the venue's own per-contract value
(`BTCUSD/ETHUSD` 0.50%, `SOLUSD/XRPUSD` 1.00% at ratification), plus the venue
maintenance margin as an unrealised buffer. Leverage is never assumed: it is read
from the instrument row. A missing `initial_margin` is a veto.
```

### 2.4 Gate 4 — delta basket limit

```diff
-NetDelta_U = Σ (delta × quantity × contract_multiplier)
-Breach if |NetDelta_U| > 2.50
+NetDelta_U = Σ_option (delta × quantity × contract_multiplier)
+           + Σ_perp   (side_sign × quantity × contract_multiplier)
+Breach if |NetDelta_U| > 2.50   (evaluated separately per Annex A underlying)
```

```diff
-- Applies separately to BTC and ETH.
+- Applies separately to each Annex A underlying; a SOL hedge may never offset
+  BTC delta.
+- A perpetual contributes `±1 × quantity × contract_multiplier` to its own
+  underlying's basket and zero to every other basket.
```

### 2.5 New Gate 8 — funding drag (hedge legs only)

```markdown
### Gate 8 — Funding drag and flip

```text
ProjectedFunding_8h = Σ (notional × funding_rate_8h)
Breach if |ProjectedFunding_8h| > 0.0005 × WalletEquity
Breach if sign(funding_8h) changes against the hedge direction for 3 consecutive cycles
```

- Only hedge legs accrue funding. A perp-only book is constitutionally absent
  and is a Gate 8 veto by construction.
- The daily drag is also folded into Gate 1's `DailyNetPnL` as `accrued_funding`.
- `funding_rate_8h` comes from the public feed and is persisted per cycle in
  `funding_rates`; a stale or missing rate is a veto.
```

### 2.6 §4 settlement time (line 223)

```diff
-Delta Exchange India settlement is dynamic at **08:00 UTC (13:30 IST)** for the
-relevant expiry cycle. The synthetic accounting epoch is **00:00 UTC**; funding
-is accrued at **00:00, 08:00 and 16:00 UTC**.
+Delta Exchange India settlement is read from the instrument's own `expiry_at`.
+At ratification BTC and ETH options expire at **12:00 UTC (17:30 IST)** and XAUT
+options at **16:00 UTC**. The synthetic accounting epoch is **00:00 UTC**;
+perpetual funding is accrued at **00:00, 08:00 and 16:00 UTC**.
```

### 2.7 §5.1 funding line (245)

```diff
-| Funding | `round(notional × funding_rate_e8 / 10^8)` per 8-hour cycle |
+| Funding | `ROUND_HALF_UP(notional × funding_rate_e8 / 10^8)` per 8-hour cycle, hedge legs only, booked to the parent `trade_id` |
```

### 2.8 §5.4 contract multipliers

```diff
 | Underlying | Fallback contract multiplier |
 |---|---|
 | BTC | 0.001 BTC per option lot |
 | ETH | 0.01 ETH per option lot |
+
+Perpetual contract values are **never** defaulted: `BTCUSD` 0.001 BTC,
+`ETHUSD` 0.01 ETH, `SOLUSD` 1 SOL, `XRPUSD` 1 XRP are read from the instrument
+row. A missing value vetoes the hedge.
```

### 2.9 §7.2 candidate evaluation order

```diff
-→ fees/funding → Gate 1…Gate 7 → execution
+→ L-1…L-7 → fees/funding → Gate 1…Gate 8 → execution
```

---

## 3. `DATABASE_SCHEMA.md` (v1.0.0 → v1.1.0)

### 3.1 §2.1 Instruments

```diff
-- Underlyings: `BTC`, `ETH`.
+- Underlyings: the Annex A register. At ratification: options `BTC`, `ETH`;
+  perpetual hedges `BTC`, `ETH`, `SOL`, `XRP`.
```

```diff
-- Option settlement: 08:00 UTC per expiry cycle.
-- Perpetual funding: 00:00, 08:00, 16:00 UTC.
+- Option settlement: the instrument's own `expiry_at` (BTC/ETH 12:00 UTC,
+  XAUT 16:00 UTC at ratification). Never a fixed clock time.
+- Perpetual funding: 00:00, 08:00, 16:00 UTC.
```

### 3.2 DDL — underlying CHECK

**Owner decision: Option 1 — explicit register in the CHECK**, enforced at the
storage layer and rebuilt once by migration 003.

- `instruments.underlying` becomes `CHECK (underlying IN ('BTC','ETH','SOL','XRP'))`.
- `positions.underlying` becomes the same set with the existing
  `underlying IS NULL OR` form.
- `market_candles.underlying` and `orders.underlying` are widened identically;
  without them a SOL or XRP hedge row could never be written.
- Because SQLite cannot alter a CHECK in place, migration 003 rebuilds the four
  tables by copy-and-rename, preserving every row and recreating every index and
  trigger. The DDL itself lives only in `DATABASE_SCHEMA.md` §6.2 (the document
  owns the only DDL block) and is generated into
  `db/migrations/003_underlying_check.sql`.

Option 2 (format-only check) was rejected: it lets the database hold an
underlying the Constitution forbids.

### 3.3 Funding fee tracking — deferred

`positions.funding_micro_usdt` and `funding_rates` already exist. They are not
sufficient for a hedge leg that accrues three cycles a day across a multi-day
hold: there is no per-cycle, per-trade audit row.

**Owner decision:** not adopted in 1.3.0. Perpetual execution and funding
accrual are Phase 6 work; adding an audit table now would create an empty ledger
that implies functionality the matcher does not have. When Phase 6 is
authorised, the table belongs in `DATABASE_SCHEMA.md` §6 (the document owns the
only DDL block) and a new generated migration, not in this proposal file.

### 3.4 Tooling consequence (blocking, easy to miss)

`tools/ci/sync_schema.py` emits **only** `001_schema.sql` and
`002_crypto_ledger.sql`, and `verify.py` compares exactly those two. A new
`003_universe_gate.sql` therefore requires:

- `TARGET_003`, `HEADER_003`, `EXPECTED_TABLES_003` in `sync_schema.py`;
- a `pairs` entry in `verify.py::check_schema_sync`;
- a §6.3 in `DATABASE_SCHEMA.md` holding the additive block;
- the migration runner (`app/db.py`) to apply 003 in order, idempotently.

Without this, `make schema` cannot produce the migration and `make verify` will
not police it.

---

## 4. CODE TOUCH LIST (VARIANT B-0, WITH RISK ANNOTATIONS)

Ordered by dependency. Each item needs a test in the same commit.

| # | File | Change | Risk if skipped |
|---|---|---|---|
| 1 | `app/adapters/delta_client.py` | Single `UNDERLYINGS` from one register constant; exact symbol→underlying map replacing `startswith` (D-01); add `turnover_usd`, `oi_value_usd`, `bid_size`, `ask_size`, `initial_margin` to `Ticker` (D-03) | Gate L-2/L-5/L-7 cannot exist; ETHFI mis-files as ETH |
| 2 | `app/config.py` / `app/main.py` | `MARKET_SYMBOLS` derives from the register; `PRIMARY_SYMBOL` unchanged | 4 rings hydrate but only 2 are read |
| 3 | `app/orchestrator.py` | Spot map for every register underlying (currently `BTCUSD`, `ETHUSD` only, `:526-530`); per-underlying rings; generic telemetry keys replacing `btc_bars`/`eth_bars` (`:363-364`); bounded option subscription per underlying | Altcoin ATM lands on a wrong reference or mid-ladder |
| 4 | `app/engine/bootstrap.py` | Accept every register underlying (`:274`, `:327-329`); oracle per underlying | Boot rejects the new universe |
| 5 | `app/engine/pipeline.py` | Liquidity Gate before proposal; **per-underlying oracle** (currently one global `oracle_state` at `:290-295`); derive `R_plan` from a technical stop instead of defaulting to `L_max` (D-04) | Dead strikes dispatch; Gate 7 evaluates the wrong index |
| 6 | `app/domain/sentinel.py` | Register-wide `UNDERLYINGS`; Gate 4 per underlying; Gate 8 funding drag; Gate 7 handles a perp leg with zero vega but a mandatory oracle check | A SOL hedge offsets BTC delta |
| 7 | `app/engine/matcher.py` | Register-wide `UNDERLYINGS`; a `PERP` execution leg type carrying funding; hedge legs booked to the parent `trade_id`; `funding_accruals` write | Funding silently disappears from net P&L |
| 8 | `app/engine/horology.py` | Docstring only (code already uses `expiry_at`); assert the 15-minute buffer against the real expiry | Stale 08:00 assumption spreads |
| 9 | `app/domain/strategies.py` | **No change** under B-0. A hedge is execution metadata on `ParentOrder`, never a `LegTemplate`, so the 20 frozen payoffs stay untouched | Editing the payoff register breaks Article IV §4.2 |
| 10 | `app/web.py` | Telemetry keys for the new underlyings; no new polling loop | Dashboard shows fabricated/blank altcoin state |

**Explicit non-goal.** No spot engine, no INR path, no private endpoint, no new
worker. The four INR spot pairs stay outside the engine.

---

## 5. TESTS TO ADD

| Test | Asserts |
|---|---|
| `tests/doctrine/test_universe_register.py` | `Annex A` list == code register == DB allowed values; a mismatch fails |
| `tests/unit/test_liquidity_gate.py` | L-1…L-7 each veto; a one-sided quote is rejected; a 6 bps spread is rejected; a 4 bps spread with 50 k OI passes |
| `tests/unit/test_pipeline.py` | resolver skips a leg that fails L-3/L-6 (no silent substitution); a passing leg still resolves |
| `tests/unit/test_delta_client.py` | `ETHFIUSD` maps to `ETHFI` or is rejected, never to `ETH`; OI/turnover parse |
| `tests/unit/test_sentinel.py` | Gate 4 is per underlying; a SOL hedge does not offset BTC; Gate 8 vetoes a funding flip |
| `tests/unit/test_matcher.py` | funding accrual is idempotent per `(trade, symbol, funding_at)`; hedge P&L books to the parent |
| `tests/unit/test_horology.py` | a 12:00 UTC expiry exits at 11:45 UTC, not 07:45 UTC |
| `tests/integration/test_dashboard.py` | telemetry carries all register underlyings, no fabricated data |

---

## 6. VERIFICATION AND PIN COMMANDS

Baseline measured on this working tree **before** any amendment:

```text
make verify      PASS (all doctrine gates)
tests/unit       255 tests OK
tests/integration 19 tests OK
tests/doctrine    13 tests OK
make test        FAIL — 3 smoke tests, because the 6262 daemon is not running
pytest           not installed in this environment
```

So "make test passes" can only mean "with the daemon live". Use the split below.

```bash
# A. Document mirror (root -> docs/), read-only check
make docs
python3 tools/ci/sync_docs.py --check

# B. Generated migrations
make schema
python3 tools/ci/sync_schema.py --check

# C. Offline suites (these must pass before the pin)
python3 -m unittest discover -s tests/unit -v
python3 -m unittest discover -s tests/integration -v
python3 -m unittest discover -s tests/doctrine -v

# D. Full suite, with the daemon live in another shell (make run)
make test

# E. Live smoke only, daemon live
make smoke

# F. Re-pin and prove the pin
make pin
make verify

# G. Optional, only if pytest is installed (it is not, today)
python3 -m pip install pytest
pytest tests/doctrine -v
```

Expected states:

| Step | Expected |
|---|---|
| A/B | `PASS`, zero drift |
| C | `OK` on all three suites |
| D/E | `OK` only while `127.0.0.1:6262` is serving |
| F (before pin) | T-DOC-01 FAIL on every edited protected document — this is the proof the pin is not silently skipped |
| F (after pin) | `all doctrine gates passed` |

---

## 7. ROLLBACK

The amendment is text + a generated migration. Rollback before any DB write is
`git checkout` of the root documents and `make docs && make schema && make pin`.
After migration 003 has run against a database, rollback requires restoring the
pre-amendment backup (`make backup` writes one checksummed zip to
`~/Dashboard/TradingBackups/Sandwich/`); SQLite cannot reverse a table rebuild in
place. Take the backup **before** step B.
