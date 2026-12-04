# SANDWICH — CLOSURE EVIDENCE

**Capture:** 2026-12-04T09:48Z (15:18 IST), after `POWER_OFF`, WAL checkpoint and
backup.
**Database:** `data/sandwich.db` (179,744,768 bytes, `PRAGMA integrity_check = ok`)
**State at capture:** `POWER_OFF`, `shutdown_clean = 1`, 0 active positions.

This file is the raw evidence behind `postmortem/POSTMORTEM.md`. It is
deliberately mechanical: every figure is either a direct query result or a
derived arithmetic value, and the SQL is in `postmortem/evidence/queries.sql`.
Machine-readable output is in `postmortem/evidence/final_metrics.json`; the
final `/api/*` JSON snapshots are in `postmortem/evidence/api/`.

---

## 1. Artifact checksums

```text
4f677e5801ee7faf0c94a4ccd084a9b9cbabf7b0e150b67979f586763114e2b1  data/sandwich.db
669bc571f405462104eed986a519a037f566ae09bd726aff59df9fe541fc90b4  ~/Dashboard/TradingBackups/Sandwich/Sandwich-backup-20261204-094812.zip
```

The backup was verified by `make backup` (`verification: PASS`, no pruned
archives) and is 26,633,566 bytes. It contains the checkpointed database and
`protected.manifest.json` only — no `.env`, key, token or loose file.

Git at closure: branch `main`, 60 commits, last commit `74cabc9` dated
2026-11-27, working tree clean before archival.

---

## 2. Lifecycle and process evidence

Final boot: `2026-12-04T02:29:18.129Z`
Final shutdown: `2026-12-04T09:48:04.022Z`
Uptime of final session: 7 h 18 m 46 s.

`POST /api/power/state` returned:

```json
{"current_state": "POWER_OFF", "lifecycle_ok": true,
 "previous_state": "AUTOTRADER_RUNNING", "resources_torn_down": true,
 "status": "ACCEPTED", "timestamp_utc": "2026-12-04T09:47:54.000Z"}
```

The subsequent `/api/health` returned `workers: 0`, `workers_allowed: false`.
The `com.sandwich.server` launchd job was booted out; port 6262 is free and no
Sandwich process remains. The server had 0 open positions, so `POWER_OFF` did
not violate the Article invariant.

---

## 3. Dataset volume

| Table | Rows |
|---|---:|
| `positions` | 509 |
| `orders` | 509 |
| `score_events` | 482 |
| `wallet_ledger` | 1,717 |
| `market_candles` | 348,769 |
| `market_assessments` | 25,291 |
| `signal_events` | 482 |
| `risk_events` | 5,449 |
| `pipeline_funnel` | 1,817 |
| `instruments` | 5,708 |
| `opportunity_events` | 10,416 |
| `system_logs` | 5,180 |
| `constitutional_audit_log` | 39 |

Candles span 2026-11-13T04:10Z to 2026-12-04T09:35Z across 174 symbols.
Assessments span 2026-11-20T03:00Z to 2026-12-04T09:35Z.
First trade opened 2026-11-20T03:40:01.610Z; last closed
2026-12-04T09:39:47.810Z (14 days 6 hours).

Instrument rows by exchange: Delta India 4,375; Binance spot 796; Binance
futures 537. Exchange health at capture: all three `OK`, 0 consecutive
failures.

---

## 4. Outcome distribution

### 4.1 Positions

| Status | Count |
|---|---:|
| CLOSED | 509 |
| Open | 0 |

| Instrument type | Count |
|---|---:|
| PERP | 234 |
| CALL | 141 |
| PUT | 128 |
| SPOT | 6 |

Positive-P&L positions: 59. Negative: 450.

### 4.2 Scorecard

| Outcome | Count | Share |
|---|---:|---:|
| WIN | 41 | 8.5062% |
| LOSS | 425 | 88.1743% |
| SCRATCH | 16 | 3.3195% |
| **Total scored** | **482** | 100% |

Average win: +251,133.46 micro-USDT (+0.251133 USDT).
Average loss: −219,983.21 micro-USDT (−0.219983 USDT).
Profit factor: 0.1101.
Expectancy: −169,157.34 micro-USDT per scored trade (−0.169157 USDT).

27 closed positions were not scored (option settlements/expiries); they are
included in the 509 position count but not in the 482 score outcomes.

---

## 5. Financial reconciliation

### 5.1 Ledger decomposition (USDT, micro)

| Entry type | Count | Delta (micro) |
|---|---:|---:|
| INITIAL_ALLOCATION | 3 | +10,000,000,000 |
| INITIAL_INR_ALLOCATION | 1 | +100,000,000 (INR) |
| REALISED_PNL | 476 | −64,254,084 |
| ENTRY_FEE | 476 | −8,655,039 |
| EXIT_FEE | 482 | −8,462,990 |
| TDS_RESERVE | 33 | −116,491 |
| FUNDING | 234 | −41,619 |
| SPOT_PROCEEDS | 6 | +575,580 |
| SPOT_COST | 6 | −579,198 |

Net USDT trading result: **−81,533,841 micro-USDT = −81.533841 USDT**.

### 5.2 Wallet balances

| Wallet | Units | Scale | USDT value |
|---|---:|---:|---:|
| DELTA_INDIA:USDT | 3,918,470,463 | 1e6 | 3,918.470463 |
| BINANCE_FUTURES:USDT | 3,000,000,000 | 1e6 | 3,000.000000 |
| BINANCE_SPOT:USDT | 2,999,995,696 | 1e6 | 2,999.995696 |
| DELTA_INDIA:INR | 100,000,000 | 1e2 | 11,299.435028 |
| **Total NAV** | | | **21,217.901187** |

Starting NAV: 10,000 USDT + 1,000,000 INR at 88.50 = **21,299.435028 USDT**.
Change: **−81.533841 USDT (−0.382798%)**.
USDT-only return on the 10,000 USDT allocation: **−0.815338%**.

### 5.3 Reconciliation flags

The `/api/wallet` reconciliation at capture:

- `nav_micro_usdt = 21,217,901,187`
- `expected_nav_micro_usdt = 21,217,901,189`
- `nav_difference_micro_usdt = −2`
- `score_vs_position_difference_micro_usdt = 116,491`
- `tds_reserved_micro_usdt = 157,598`
- `ledger_issues = []`
- `marks_missing = []`
- `reconciled = false`

The −2 micro-USDT is a rounding remainder, not a missing ledger entry. The
116,491 difference equals the TDS amount already reserved (the scorecard uses
pre-TDS P&L while the wallet carries the reserve). The engine correctly
refused to call this exact.

---

## 6. Concentration

### 6.1 By symbol

| Symbol | Exchange | Trades | Net (micro) | Net (USDT) |
|---|---|---:|---:|---:|
| SOLUSD | DELTA_INDIA | 116 | −53,683,974 | −53.683974 |
| ETHUSD | DELTA_INDIA | 30 | −2,205,883 | −2.205883 |
| C-BTC-61000-251126 | DELTA_INDIA | 2 | −2,056,562 | −2.056562 |
| C-ETH-1700-271126 | DELTA_INDIA | 15 | −2,044,303 | −2.044303 |
| P-BTC-58400-211126 | DELTA_INDIA | 1 | −2,006,733 | −2.006733 |
| P-ETH-1720-201126 | DELTA_INDIA | 20 | −1,696,521 | −1.696521 |
| BTCUSD | DELTA_INDIA | 5 | −1,599,609 | −1.599609 |
| C-ETH-1680-031226 | DELTA_INDIA | 11 | −1,539,090 | −1.539090 |
| P-BTC-59400-251126 | DELTA_INDIA | 2 | −1,460,144 | −1.460144 |
| C-BTC-60600-251126 | DELTA_INDIA | 4 | −1,378,474 | −1.378474 |

SOL alone is 65.9% of the net loss.

### 6.2 By strategy

| Strategy | Scored trades | Net (USDT) | Share |
|---|---:|---:|---:|
| STRAT-15 Expiry-Day 0DTE Gamma Scalp | 192 | −32.496101 | 39.9% |
| STRAT-02 Bear Momentum Long Put | 152 | −28.179818 | 34.6% |
| STRAT-20 Epoch-Open Multi-Tranche Scalp | 37 | −5.754199 | 7.1% |
| STRAT-12 Epoch VWAP Pullback Long Call | 29 | −4.914723 | 6.0% |
| STRAT-01 Bull Momentum Long Call | 32 | −4.429428 | 5.4% |
| STRAT-13 | 14 | −2.026921 | 2.5% |
| STRAT-17 | 8 | −1.417190 | 1.7% |
| STRAT-18 | 7 | −1.080444 | 1.3% |
| STRAT-06 | 6 | −0.642922 | 0.8% |
| STRAT-05 | 3 | −0.352781 | 0.4% |
| STRAT-03 | 1 | −0.225500 | 0.3% |
| STRAT-11 | 1 | −0.013812 | 0.02% |

### 6.3 By regime

| Regime | Trades | Net (USDT) |
|---|---:|---:|
| REG-01 | 238 | −41.451689 |
| REG-02 | 237 | −39.215923 |
| REG-03 | 6 | −0.720290 |
| REG-05 | 1 | −0.145937 |

---

## 7. Daily results

| Date (UTC) | Closed | Net (USDT) | Winners |
|---|---:|---:|---:|
| 2026-11-20 | 53 | −7.713601 | 1 |
| 2026-11-21 | 2 | +0.841804 | 1 |
| 2026-11-22 | 12 | −3.263014 | 0 |
| 2026-11-23 | 28 | −3.399535 | 2 |
| 2026-11-24 | 44 | −7.135028 | 2 |
| 2026-11-25 | 30 | +1.762336 | 14 |
| 2026-11-26 | 79 | −10.455101 | 10 |
| 2026-11-27 | 21 | −1.681105 | 5 |
| 2026-11-28 | 84 | −11.881510 | 9 |
| 2026-11-29 | 8 | −0.628289 | 0 |
| 2026-12-01 | 6 | −2.328097 | 0 |
| 2026-12-02 | 86 | −19.798539 | 10 |
| 2026-12-03 | 15 | −3.699527 | 0 |
| 2026-12-04 | 41 | −12.113526 | 5 |

Only 2 of 14 days were positive. No date is missing; the engine was not
running on 2026-11-30 (no trades recorded).

---

## 8. Funnel and Sentinel

| Stage | Total |
|---|---:|
| rejected_contract_selection | 765,600 |
| candles_evaluated | 25,272 |
| strategy_signals | 10,946 |
| high_volatility_assessments | 6,811 |
| bearish_opportunities | 5,986 |
| rejected_sentinel | 4,967 |
| bullish_opportunities | 4,541 |
| candidates_constructed | 3,828 |
| neutral_assessments | 3,704 |
| range_assessments | 3,773 |
| rejected_stale_snapshot | 2,231 |
| positions_closed | 482 |
| paper_entries | 482 |
| insufficient_assessments | 457 |
| losses | 425 |
| wins | 41 |
| scratches | 16 |
| demotions | 36 |
| promotions | 2 |

The largest rejection reason is `NO_REGIME` on contract selection (765,600
across the history). Sentinel verdicts: 482 APPROVE, 4,967 VETO. The dominant
veto reasons were `UNDERLYING_CONCURRENCY_LIMIT` and `ORACLE_DIVERGENCE_OR_STALE`.

Candidate-to-entry conversion at capture: 9.77% (reporting endpoint, latest
day); full-history entries/candidates = 482 / 3,828 = 12.59%.

---

## 9. Operational incidents

- **Feed crashes:** 2,812 ERROR-level rows, overwhelmingly `public feed loop
  crashed`. Final crash 2026-12-04T09:44:09Z (`TimeoutError: The read operation
  timed out` → `TransportError`). The process remained alive and healthy-looking
  with 64 workers until the manual `POWER_OFF`.
- **Discovery outage:** 2026-11-24, Delta `/v2/products` exceeded the 5 MB body
  ceiling; discovery returned zero products for ~21 hours. Fixed in v3.0.17
  (32 MB ceiling, per-venue failure isolation).
- **Execution-math defect:** v3.0.9 corrected a `MICRO` vs `MULTIPLIER_SCALE`
  divisor that turned a 0.30% stop into 0.003% and caused instant stop-outs.
- **Watchdog race:** v3.0.13 installed a 60-second launchd watchdog; v3.0.18
  made it read-only and removed the launchd job after it raced boot and spawned
  duplicates.
- **Research pause:** `AUTOTRADER_RUNNING → TAKE_BREAK` at 2026-11-25T09:10Z
  and again at 12:09Z; resumed at 14:15Z without the documented forward-sample
  gate. See audit rows 22, 26, 31, 32.

Severity counts: ERROR 2,812; WARNING 2,316; INFO 50.

---

## 10. Verification evidence

| Check | Result |
|---|---|
| `make verify` (pre-archive tree) | all doctrine gates passed |
| Protected documents | 19/19 hashes match |
| Root/docs mirrors | 19/19 byte-identical |
| Paper isolation | no order-routing or overfitting tokens |
| Schema sync | migrations 001–006 in sync |
| Identity scrub | no legacy venue or port residue |
| Background work | no un-gated thread/timer/poller |
| Port pin | `APP_PORT=6262` in config, template and Makefile |
| `make test` | **453 tests, OK, 28.010 s** |
| `PRAGMA integrity_check` | ok |
| Backup verification | PASS |

`make verify` was run on the tree *before* the specification documents were
moved into `postmortem/documents/`. After the move, the doctrine gate that
reads root `ARCHITECTURE.md`, `PROJECT_OVERVIEW.md` and
`DATABASE_SCHEMA.md` cannot run without restoring those paths. The pinned
`docs/` mirrors are untouched, so the frozen hashes remain verifiable.

---

## 11. Reproducibility

```bash
cd ~/Documents/Apps/Sandwich
sqlite3 -readonly data/sandwich.db < postmortem/evidence/queries.sql
python3 -m json.tool postmortem/evidence/final_metrics.json
shasum -a 256 -c postmortem/evidence/checksums.txt   # run from the repo root
```

`checksums.txt` records the database and backup archive. The API snapshots in
`postmortem/evidence/api/` were captured live at 2026-12-04T09:45Z, before
`POWER_OFF`; the database is the authoritative record.
