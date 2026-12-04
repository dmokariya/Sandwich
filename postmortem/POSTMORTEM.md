# SANDWICH — POSTMORTEM

**Status:** CLOSED
**Closure date:** 2026-12-04
**Venue scope:** Delta Exchange India (public REST/WS), Binance spot and USDⓈ-M
futures (public REST/WS)
**Execution mode:** paper only, one baseline contract per parent trade
**Final account state:** `POWER_OFF`, 0 open positions, 509 closed positions
**Final paper NAV:** 21,217.901187 USDT (statutory rate 88.50 INR/USDT)

This document closes the Sandwich project. It records what was built, what it
actually did with real public market data, what it earned and lost, why the
result is negative, and what should be carried forward. Every number below is
reproducible from `data/sandwich.db` using the queries in
`postmortem/evidence/queries.sql`; the capture-time API snapshots are in
`postmortem/evidence/api/`.

---

## 1. Executive summary

Sandwich shipped as a deterministic, loopback-only paper-trading engine: 35
Python modules (15,782 lines), 47 test modules (8,753 lines), 60 commits over
nine days, and a live runtime that persisted 5,708 instruments across three
venues and evaluated 25,272 closed-bar assessments.

It then lost money on every significant measure that matters:

| Measure | Result |
|---|---|
| Closed paper trades | 509 (482 scored) |
| Scored outcomes | 41 WIN / 425 LOSS / 16 SCRATCH |
| Win rate (scored) | **8.51%** |
| Net realised P&L | **−81.533839 USDT** |
| Return on 10,000 USDT trading capital | **−0.816%** |
| Return on total starting NAV (21,299.435028 USDT) | **−0.383%** |
| Gross trading P&L before fees | −64.254084 USDT |
| Fees paid (entry + exit) | 17.118029 USDT |
| TDS reserved | 0.116491 USDT |
| Funding paid | 0.041619 USDT |
| Profit factor | **0.110** |
| Expectancy per scored trade | **−0.1692 USDT** |
| Positive trading days | 2 of 14 |
| Peak NAV | 21,299.435028 USDT (the starting balance; never exceeded) |

The loss is small in percentage terms only because the account was large
relative to one-contract sizing. The *process* is clearly negative: a 0.11
profit factor and an 8.5% win rate are not a rounding error, and the two
highest-volume strategies generated 74% of the loss. The engine was not
unlucky; it was systematically buying a low-probability continuation after a
closed bar and paying fees to do it.

The project is closed because the forward sample failed the only test that
mattered — positive expectancy after costs — not because of a single crash.

---

## 2. Mandate and constraints

The project was governed by `SANDWICH_CONSTITUTION.md` and the root
specifications. The constraints that shaped the outcome:

- **Paper only.** No API key, no private endpoint, no order submission,
  deposit, withdrawal or transfer. The Delta adapter is an allowlist of public
  routes and public WebSocket channels.
- **One address.** `127.0.0.1:6262`, fixed; the server refuses to fall back to
  another port.
- **Integer money.** Paise, micro-USDT and satoshi only; no floating-point
  money.
- **One baseline contract** per parent trade. Layer 3 diagnostics never change
  size.
- **50-trade daily ceiling**, never a quota.
- **Layer 4 Sentinel** is the final authority and is air-gapped from strategy
  statistics.
- **`POWER_OFF` is inert** and is refused while any position is open.
- **Frozen documents** are SHA-256 pinned; boot fails closed on hash drift.
- **No background threads, timers or pollers** outside the lifecycle.

None of these were weakened. The closure itself respected the state machine:
all 509 positions were already `CLOSED`, so `POWER_OFF` was legal.

---

## 3. What was built

| Area | Module(s) | State at closure |
|---|---|---|
| Loopback server, fixed port | `app/main.py`, `app/web.py` | Implemented |
| PowerGate state machine | `app/state.py` | Implemented |
| SQLite WAL + FULL harness | `app/db.py`, `db/migrations/001–006` | Implemented |
| Protected-document hashing | `app/integrity.py`, `protected.manifest.json` | 19/19 PASS |
| Secret redaction | `app/redaction.py` | Implemented |
| Backup / restore / prune | `app/backup.py`, `tools/backup.py` | Implemented |
| Doctrine CI gates | `tools/ci/verify.py` | All PASS at final pre-archive run |
| Delta public adapter | `app/adapters/delta_client.py` | Implemented |
| Binance public adapter | `app/adapters/binance_client.py` | Implemented |
| G0–G7 regime classifier | `app/domain/regimes.py` | Implemented |
| 20 strategy contracts | `app/domain/strategies.py` | Implemented |
| Layer 4 Sentinel | `app/domain/sentinel.py` | Implemented |
| Closed-bar signals and triggers | `app/domain/signals.py`, `app/domain/triggers.py` | Implemented |
| Directional intelligence | `app/domain/intelligence.py` | Implemented |
| Venue discovery and capability matrix | `app/domain/venue.py`, `app/domain/venues.py` | Implemented |
| Wallet and atomic ledger | `app/domain/wallet.py` | Implemented |
| Scorecard | `app/engine/scorecard.py` | Implemented |
| Synthetic matcher | `app/engine/matcher.py` | Implemented |
| Direct perp/spot/INR execution | `app/engine/direct.py` | Implemented |
| Automatic exits | `app/engine/position_manager.py` | Implemented |
| Horology and expiry buffers | `app/engine/horology.py` | Implemented |
| Dispatch pipeline and funnel | `app/engine/pipeline.py`, `app/engine/funnel.py` | Implemented |
| Learning and promotion gates | `app/engine/learning.py` | Implemented |
| Orchestration and lifecycle | `app/orchestrator.py`, `app/engine/bootstrap.py` | Implemented |
| Reactive dashboard | `app/templates/index.html`, `app/static/app.js` | Implemented |

Repository totals at closure: **60 commits**, first commit 2026-11-19, last
commit 2026-11-27 (`74cabc9`). Working tree clean before archival. Doctrine
gates passed on the final pre-archive tree: 19/19 protected hashes, 19/19
root/docs mirrors, paper isolation, schema sync, identity scrub, no un-gated
background work, port 6262 pinned, `.env` untracked.

---

## 4. What actually ran

The engine was live from **2026-11-20T03:08Z** to **2026-12-04T09:44Z**, with
restarts. The last trading fill closed at **2026-12-04T09:39:47Z**. The last
process boot was **2026-12-04T02:29:18Z** and it ran for 7h15m before the feed
thread died.

Runtime volume:

| Metric | Count |
|---|---|
| Instruments persisted | 5,708 (Delta 4,375; Binance spot 796; Binance futures 537) |
| Closed 5-minute candles | 348,769 across 174 symbols |
| Closed-bar assessments | 25,272 |
| Strategy signals | 10,946 (funnel total) |
| Candidates constructed | 3,828 |
| Paper entries | 482 |
| Sentinel vetoes | 4,967 |
| Contract-selection rejects | 765,600 (`NO_REGIME`) |
| Rejected stale snapshots | 2,231 |
| Opportunity events | 10,416 |
| Wallet ledger rows | 1,717 |
| Risk events | 5,449 |
| System log rows | 5,180 (2,812 ERROR, 2,316 WARNING, 50 INFO) |
| Equity snapshots | 14 |
| Audit rows | 39 |

The funnel is healthy in the engineering sense — the engine saw the market,
classified it, constructed candidates, applied the Sentinel and executed. It is
unhealthy in the economic sense: the candidates it approved lost.

Trade mix: 234 perpetuals, 141 calls, 128 puts, 6 spot. 503 trades on Delta
India, 6 on Binance spot.

---

## 5. Financial outcome

### 5.1 Account

The paper account started with:

- 10,000 USDT initial USDT allocation, plus
- 1,000,000 INR (100,000,000 paise) initial INR allocation valued at the
  statutory 88.50 rate = 11,299.435028 USDT.

Total starting NAV: **21,299.435028 USDT**.

At closure:

- USDT wallets: 9,918.466159 USDT total
  (Delta 3,918.470463 + Binance futures 3,000.000000 + Binance spot 2,999.995696;
  6,000 USDT had been moved internally to the Binance venues).
- INR wallet: 1,000,000 INR (unchanged).
- Total NAV: **21,217.901187 USDT**.

Net change: **−81.533841 USDT**, or **−0.383%** of starting NAV. The USDT-only
trading result is **−81.533841 on 10,000 = −0.815%**.

Reconciliation at capture reported `reconciled: false` with
`nav_difference_micro_usdt = -2` (two micro-USDT of rounding) and a
`score_vs_position_difference_micro_usdt = 116,491` equal to the TDS reserve.
Both are documented in `postmortem/EVIDENCE.md`; the ledger itself balances.

### 5.2 P&L decomposition

| Component | USDT |
|---|---:|
| Gross trading P&L (before fees) | −64.254084 |
| Entry fees | −8.655039 |
| Exit fees | −8.462990 |
| TDS reserved | −0.116491 |
| Funding paid | −0.041619 |
| Spot proceeds/cost net | −0.003618 |
| **Net** | **−81.533841** |

Fees alone are 21.0% of the net loss. But removing fees still leaves
−64.25 USDT of raw trading loss, so this is **not primarily a cost problem**.
The strategy was wrong before friction.

### 5.3 Distribution

| Outcome | Count | Share |
|---|---:|---:|
| WIN (`≥ +0.35R` band) | 41 | 8.51% |
| LOSS (`< −0.10R`) | 425 | 88.17% |
| SCRATCH | 16 | 3.32% |

Average win: +0.251133 USDT. Average loss: −0.219983 USDT. The engine wins
slightly more per win than it loses per loss but wins far too rarely.

Average holding time: 5,770 seconds (96 minutes); shortest 0.84 seconds,
longest 71.7 hours.

### 5.4 Where the loss came from

By instrument:

| Symbol | Trades | Net P&L (USDT) | Share of loss |
|---|---:|---:|---:|
| SOLUSD (perp) | 116 | −53.683974 | 65.9% |
| ETHUSD (perp) | 30 | −2.205883 | 2.7% |
| BTC options (various) | — | −2.056562 | 2.5% |
| ETH 1700 call | 15 | −2.044303 | 2.5% |
| BTC 58400 put | 1 | −2.006733 | 2.5% |

By strategy:

| Strategy | Trades | Net P&L (USDT) | Share of loss |
|---|---:|---:|---:|
| STRAT-15 Expiry-Day 0DTE Gamma Scalp | 192 scored | −32.496101 | 39.9% |
| STRAT-02 Bear Momentum Long Put | 152 scored | −28.179818 | 34.6% |
| STRAT-20 Epoch-Open Multi-Tranche Scalp | 37 | −5.754199 | 7.1% |
| STRAT-12 Epoch VWAP Pullback | 29 | −4.914723 | 6.0% |
| STRAT-01 Bull Momentum Long Call | 32 | −4.429428 | 5.4% |

STRAT-15 and STRAT-02 together account for **74.4%** of the net loss. Both are
short-horizon directional entries with tight stops; both were re-armed on
almost every closed bar.

By regime: REG-01 −41.45 USDT (238 trades), REG-02 −39.22 USDT (237 trades).
The two regimes are effectively the entire sample.

Daily results were negative on 12 of 14 trading days. The only positive days
were 2026-11-21 (+0.84) and 2026-11-25 (+1.76). The worst days were 2026-12-02
(−19.80), 2026-12-04 (−12.11, partial day) and 2026-11-28 (−11.88).

---

## 6. Findings and root causes

### F1. No post-cost edge in the signal set (primary)

Win rate 8.51%, profit factor 0.110, expectancy −0.169 USDT/trade. The loss is
negative even before fees. The twenty-contract register was never validated on
a forward sample; it was a plausible set of textbook setups. When run against
real public candles, continuation after a closed bar was the wrong bet in the
sampled regimes.

**Evidence:** `postmortem/EVIDENCE.md` §3; `score_events` aggregates.

### F2. SOL perpetual churn dominated the loss

116 SOL perp trades produced −53.68 USDT (65.9% of the total). The engine
re-entered SOL on almost every closed bar with a `0.3%` ATR stop
(`atr_stop_fraction: 0.003`), so a normal intra-bar wiggle plus round-trip
friction produced a near-guaranteed small loss. One-parent-per-underlying was
only added on 2026-11-25 (v3.0.13), after most of the damage.

**Evidence:** `positions` grouped by symbol; the 2026-12-04 SOL metadata rows.

### F3. Stop distance below the friction floor

Direct instruments used a 0.3% stop while entry + exit fees, GST and slippage
consumed a meaningful fraction of that move. The `EDGE_BELOW_COSTS` gate was
added in v3.0.9, but it gated *target* coverage; it did not stop the engine
from taking many small stop-outs that were structurally unprofitable. The
average loss (−0.22 USDT) on a one-contract SOL position is consistent with
stop-outs that are mostly friction.

**Evidence:** `positions.metadata_json` contains `atr_stop_fraction` and the
fee fields on every SOL trade; `wallet_ledger` shows 476 entry and 482 exit
fees.

### F4. The research pause was correct; the resume was premature

On 2026-11-25 the owner placed the engine in `TAKE_BREAK` after a deduplicated
sample of 35 unique signals produced 2 wins / 33 losses and −4.94 USDT.
The documented resume condition was a forward sample with positive expectancy
under the one-parent-per-underlying and 0.25% daily-loss floor. The audit log
shows `TAKE_BREAK → POWER_ON → AUTOTRADER_RUNNING` at
**2026-11-25T14:15:21Z** — roughly two hours after the pause — and trading
continued to 2026-12-04. The forward sample never demonstrated positive
expectancy; it confirmed the negative one.

This is the central governance finding: the pause logic was right, the resume
gate was not enforced.

**Evidence:** `constitutional_audit_log` rows 22, 26, 31, 32; `CHANGELOG.md`
entry “OWNER DECISION: RESEARCH PAUSE (TAKE_BREAK)”.

### F5. A dead feed looked healthy

The public WebSocket feed thread crashed repeatedly on read timeouts. There
were **2,812 ERROR rows**, almost all “public feed loop crashed”, including 12
crashes on the final day. The last crash at **2026-12-04T09:44:09Z** left the
process alive, the port listening and `/api/health` returning `ok: true` with
`workers: 64`, while no new market data was arriving.

The watchdog was deliberately made read-only and its launchd job removed in
v3.0.18 after it raced boot and spawned duplicates. The result was a zombie:
healthy socket, dead feed, no automatic recovery.

**Evidence:** `system_logs` subsystem `feed`; `logs/sandwich.log` tail.

### F6. Discovery and execution-math defects consumed early sample

Two implementation defects distorted the first days:

- The Delta `/v2/products` payload crossed the 5 MB ceiling on 2026-11-24 and
  discovery returned zero products for about 21 hours (v3.0.17 raised the
  ceiling to 32 MB and isolated venue failures).
- The direct stop/target math divided by `MICRO` instead of `MULTIPLIER_SCALE`,
  turning a 0.30% planned loss into 0.003% and causing instant stop-outs
  (v3.0.9).

Both were fixed, but the early sample is contaminated. The later sample
(2026-12-02 onward) was still negative, so the fixes did not create an edge.

### F7. Documentation drifted from the runtime

`README.md` still claimed “the runtime still contains no domain implementation”
while the tree contained 15,782 lines of domain code and 509 executed trades.
Frozen specifications described intent; the running system had moved well past
them. This is a credibility problem for a governance-heavy project: the
documents were more aspirational than descriptive.

### F8. Reconciliation was exact in spirit, not in fact

The final reconciliation is off by 2 micro-USDT and reports `reconciled:
false`. The score-vs-position difference (116,491 micro-USDT) equals the TDS
reserve, which is expected, but the NAV identity is not bit-exact. For a
project whose selling point is integer accounting, “2 micro-USDT” is small but
the flag is correct: it was not exact.

### F9. Over-fan-out of venues and classes

The engine persisted 5,708 instruments across Delta and Binance and evaluated
174 candle-bearing symbols, but the realised sample was concentrated in two
strategies and one symbol. Breadth added operational surface (discovery,
hydration, per-venue health, cross-quote rejections) without adding
diversification of the actual bet.

---

## 7. What worked

- **Paper isolation held.** No private endpoint, API key, order submission or
  withdrawal was ever added. The doctrine gate for capability tokens passed on
  the final tree.
- **The state machine held.** `POWER_OFF` was refused while positions were
  open; at closure all positions were closed and the transition was legal.
- **The accounting substrate held.** Integer units, append-only ledger,
  funding, TDS, fees and wallet mirrors reconciled to within 2 micro-USDT after
  1,717 ledger rows and 509 trades.
- **Observability held.** The funnel, risk events, system logs, audit log and
  scorecard made the failure legible instead of mysterious. The postmortem
  exists because the engine recorded its own evidence.
- **Governance held.** 19 protected documents, byte-identical mirrors,
  hash-pinned boot, redaction, backups and a doctrine suite that fails closed.
- **The engineering shipped.** 60 commits, 453 passing tests, six migrations,
  a live dashboard and a multi-venue public adapter in nine days.

The failure was economic, not architectural. That distinction matters for
what to reuse.

---

## 8. Timeline

| Date (UTC) | Event |
|---|---|
| 2026-11-19 | Scaffold, governance, backup harness, port 6262; dashboard and orchestrator cut over |
| 2026-11-20 03:08 | First live paper boot; 10,000 USDT + 10 lakh INR seeded |
| 2026-11-20 | Execution-math and cost-gate fixes; native INR routing; full reconciliation |
| 2026-11-20–24 | 129 raw parents on 35 unique signals; 2 wins / 33 losses on deduplicated sample |
| 2026-11-24 | Delta discovery payload crosses 5 MB; ~21 hours of zero products |
| 2026-11-25 09:10 | Owner places engine in `TAKE_BREAK` |
| 2026-11-25 12:09 | Second `TAKE_BREAK` after restart |
| 2026-11-25 14:15 | `TAKE_BREAK → POWER_ON → AUTOTRADER_RUNNING`; trading resumes |
| 2026-11-25 | Payload ceiling raised; venue isolation; watchdog made read-only |
| 2026-11-27 | Startup handshake fixed (bind before warm-up); last commit |
| 2026-12-02 | Worst day: −19.80 USDT |
| 2026-12-04 09:39 | Last trade closes (SOL perp, −0.71 USDT) |
| 2026-12-04 09:44 | Feed loop crashes and stays dead |
| 2026-12-04 | Owner closes the project; `POWER_OFF`, backup, archive |

---

## 9. Why the project is closed

The closure is a decision, not an incident. The engine was technically
functional and honest about its results, but it produced a negative forward
sample under its own frozen rules:

1. **Negative expectancy after costs**, confirmed across 482 scored trades and
   14 days, including the post-fix period.
2. **Concentrated failure** in two strategies and one symbol, with no evidence
   that the remaining register would behave differently.
3. **The resume gate failed**: the documented precondition for leaving
   `TAKE_BREAK` was not met, so continuing to run would have been an
   unaudited experiment rather than a validated system.
4. **Operational fragility**: a dead feed thread could leave a “healthy”
   process with no market data, and the supervisor had been removed.
5. **Diminishing return on further tuning**: the next iteration would need a
   new hypothesis and a fresh out-of-sample design, not another parameter
   change on the same 14 days.

Stopping preserves the evidence and the capital (paper). Continuing would
generate more correlated observations of the same negative edge.

---

## 10. Lessons to carry forward

1. **Gate resume on a forward sample, not on a fix.** A bug fix or a new guard
   is not evidence of edge. The `TAKE_BREAK` precondition should be a hard,
   automated gate, not an owner convention.
2. **Make liveness a health invariant.** A process is not healthy if its feed
   thread is dead. Health must include last-event age and worker liveness, and
   a supervisor must be allowed to restart without racing boot.
3. **Size the stop against friction, not against ATR alone.** A stop inside
   the round-trip cost envelope is a fee pump. Enforce a minimum
   stop-to-friction ratio at candidate construction.
4. **Cap churn per instrument and per strategy.** One parent per underlying is
   necessary but not sufficient; a cooldown after a stop-out would have cut the
   SOL loss dramatically.
5. **Validate concentration before broadening.** Two strategies and one symbol
   produced most of the loss. A smaller, deeper sample beats a wide universe
   with a shallow edge.
6. **Keep docs generated from runtime facts.** A README that says “no domain
   implementation” next to 15k lines of engine is worse than no README.
7. **Record the negative result.** The most valuable output of this project is
   the evidence that these twenty setups, at this horizon and stop distance,
   did not work on this sample.

---

## 11. Disposition

- The live server was placed in `POWER_OFF`, the `com.sandwich.server` launchd
  job was unloaded, and the process was stopped. Port 6262 is free.
- The SQLite database was checkpointed (WAL truncated) and archived with a
  checksum. No `.env`, key or credential is in the archive.
- All 509 positions were already `CLOSED`; there is nothing open to settle.
- The important governance and specification documents were moved into
  `postmortem/documents/`; the pinned `docs/` mirrors remain in place so the
  frozen hashes stay verifiable.
- The engine code, tests, migrations and static assets remain in the repository
  as an archive. Do not restart it expecting a different result without a new
  hypothesis and a new out-of-sample period.

### If the project is ever revived

1. Read `postmortem/EVIDENCE.md` and the queries first.
2. Do not reuse the 2026-11-20–12-04 sample as validation; it is in-sample now.
3. Re-run the doctrine suite before any boot. Note that the pre-archive tree
   passed all gates; after moving root specifications, the gate that reads root
   `ARCHITECTURE.md` / `PROJECT_OVERVIEW.md` / `DATABASE_SCHEMA.md` will need
   those paths restored or the gate updated.
4. Restore the database from the archive, set `POWER_ON`, and require a written
   forward-test plan before `AUTOTRADER_RUNNING`.

---

## 12. Archive index

| Path | Contents |
|---|---|
| `postmortem/POSTMORTEM.md` | This document |
| `postmortem/EVIDENCE.md` | Raw metrics, table counts, checksums, provenance |
| `postmortem/README.md` | Archive guide |
| `postmortem/documents/` | Moved root specifications and changelog |
| `postmortem/evidence/queries.sql` | Reproducible SQL for every figure |
| `postmortem/evidence/api/` | Final `/api/*` JSON snapshots |
| `postmortem/evidence/final_metrics.json` | Machine-readable summary |
| `postmortem/evidence/checksums.txt` | SHA-256 of database and archive |

---

*Closed 2026-12-04. The engine did what it was built to do; the hypothesis did
not survive contact with the market.*
