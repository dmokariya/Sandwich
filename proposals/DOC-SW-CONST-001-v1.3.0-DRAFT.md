# SANDWICH — CONSTITUTION AMENDMENT PROPOSAL 1.3.0

**Target document:** `SANDWICH_CONSTITUTION.md` (`DOC-SW-CONST-001`)
**Current version:** `1.2.0-LOCKED`
**Proposed version:** `1.3.0-LOCKED`
**Status:** `DRAFT — AWAITING OWNER SIGN-OFF`
**Date:** 2026-11-19
**Evidence:** `proposals/UNIVERSE-INGESTION-AUDIT.md` (`DOC-SW-AUDIT-001`)
**Downstream diff:** `proposals/DOWNSTREAM-AMENDMENT-DIFFS.md`

> Nothing in this file is in force. The protected document, its `docs/` mirror,
> the manifest and the migrations are untouched. Application of this amendment
> requires the owner's explicit approval of §B (funding mechanism), the diffs,
> `make docs`, `make schema` and `make pin`, in that order.

---

## A. SUMMARY OF THE PROPOSED CHANGE

| Clause | Action | Effect |
|---|---|---|
| Preamble version / phase | amend | `1.3.0-LOCKED`, phase `0.4.0-INIT — UNIVERSE AND LIQUIDITY GATE` |
| Art. IV §4.5 | replace | Option universe becomes a pinned, owner-maintained **verified-chain register**; perps gain a bounded **hedge and basis** role; standalone directional perp trading stays banned |
| Art. IV §4.6 | **new** | **Liquidity Gate**: no candidate may be dispatched from a contract that fails L-1…L-7 |
| Art. IV §4.7 | **new** | Universe expansion is owner-only; no runtime or configuration expansion |
| Art. IV §4.1, §4.2, §4.3, §4.4 | unchanged | Exactly 20 strategies; distinct payoff; bounded `L_max`; no runtime add/remove |
| Art. V | unchanged | 120 buckets preserved exactly |
| Art. VI–VIII | unchanged | Scoring, 50-trade ceiling, Sentinel unchanged |
| Art. IX §9.2 | amend | Settlement time corrected to the venue's published expiry (currently 12:00 UTC for BTC/ETH options, 16:00 UTC for XAUT), read per instrument |
| Schedule A | amend | ADR range corrected to ADR-012; Annex A added as a binding schedule |
| Schedule B | amend | New enforcement rows for §4.5, §4.6, §4.7 |
| Annex A | **new** | Instrument universe register v1.0 |

**Deliberately not changed:** paper-only isolation (Art. I), no-retrofit rule
(Art. II), 7-day horizon (Art. III), 20-strategy count (Art. IV §4.1), R-multiple
classifier (Art. VI §6.0), +10/−5 arithmetic, 50-trade ceiling (Art. VII),
fail-closed Sentinel (Art. VIII), holding horizons (Art. IX §9.3), port and
zero-CPU rules (Art. X).

---

## B. OWNER DECISION REQUIRED — FUNDING / BASIS MECHANISM

The audit proved there is **no** funding-rate or basis strategy in the
registered twenty, and that one cannot be added by editing §4.5 alone. Two
mutually exclusive variants are presented. **Variant B-0 is recommended.**

### Variant B-0 (recommended) — perps as a bounded hedge and basis overlay

Keep the register at exactly 20 option strategies. A perp leg is permitted only
as a **hedge leg of an option parent**, sized to flatten net delta, and its
funding P&L accrues to the parent trade's net realised result. Pure perp-only
carry remains prohibited.

- Article IV, V, VI untouched in structure; 120 buckets intact.
- Delta-neutral funding capture is reachable as: long option + short perp
  (or the reverse), where the perp is the hedge and funding is an economic
  consequence, not a standalone thesis.
- Requires: Gate 4 per-underlying delta, funding accrual in the matcher,
  `funding_rates` persistence, perp margin in Gate 3.
- Does **not** deliver a pure spot-vs-perp basis book. That remains out of scope.

### Variant B-1 — a 21st "funding and basis carry" strategy

Authorise a genuine standalone perp/spot carry strategy.

- Amends §4.1 (20→21), Article V (120→126 buckets), §4.2 (new payoff class with
  its own `L_max`), §4.3 (carry has no natural bounded tail; a synthetic bound
  and a hard funding-flip stop must be defined), Gates 4 and 7 (no vega; delta
  becomes the primary exposure), Article VII accounting, and the seeded-bucket
  count and every test that asserts `== 120`.
- This is a **Phase 6 constitutional change**, not a Phase 5 patch. It should
  have its own amendment, its own ADR, and its own risk review.

**Owner selection:** `B-0` ☐   `B-1` ☐   `defer` ☐

The draft below is written for **B-0** and leaves a single marked placeholder
where B-1 would replace §4.5(2).

---

## C. AMENDMENT RECORD (to append verbatim at the end of the document)

**Amendment 1.3.0 (2026-11-19).** Article IV §4.5 is replaced to define the
instrument universe through a pinned **verified-chain register** (Annex A)
rather than a hard-coded BTC/ETH pair, and to state the exact role permitted to
perpetual futures. New §4.6 freezes a **Liquidity Gate** that forbids dispatch
from any contract failing the depth, spread, open-interest or turnover tests in
`RISK_MANAGEMENT.md` §2B. New §4.7 states that the universe may only change by
owner amendment and never at runtime. Article IX §9.2 is corrected: Delta
Exchange India settles BTC/ETH options at **12:00 UTC** and XAUT options at
**16:00 UTC**, so settlement is read from each instrument's own `expiry_at`
instead of a fixed 08:00 UTC assumption. Schedule A adds Annex A and corrects
the ADR range to ADR-012. Schedule B gains the corresponding enforcement rows.

**Rationale.** The owner requested expansion of the tradeable universe beyond
BTC and ETH. A public-feed audit of all 1,323 live Delta Exchange India products
(`DOC-SW-AUDIT-001`) found that (a) no altcoin option chain exists — options are
listed only on BTC, ETH and XAUT; (b) fourteen watchlist underlyings have a
perpetual, but only BTC, ETH, SOL and XRP clear 5 M USD daily turnover, 1 M USD
open interest and a 5 bps spread; (c) the existing pipeline enforces no
liquidity test at all, so a one-lot wide quote is a valid candidate. The
amendment therefore expands what *may* be traded only where the venue and the
gate can prove tradability, and it makes the gate a constitutional precondition
rather than an implementation detail. No statistical metric, score, backtest or
service flag may widen the universe.

**Non-effect.** This amendment adds no private endpoint, no credential, no
order-routing path, no historical store and no strategy. It does not change the
20-strategy count, the 120 buckets, the R-multiple bands, the 50-trade ceiling
or the fail-closed Sentinel.

---

## D. EXACT TEXT DIFF

### D.1 Preamble (lines 3–6)

```diff
-**Version:** `1.2.0-LOCKED`
-**Status:** `PERMANENT — CRYPTO OPTIONS FREEZE`
-**Phase:** `0.3.2-INIT — ECONOMIC R-MULTIPLE AMENDMENT`
+**Version:** `1.3.0-LOCKED`
+**Status:** `PERMANENT — UNIVERSE AND LIQUIDITY GATE`
+**Phase:** `0.4.0-INIT — VERIFIED-CHAIN UNIVERSE`
```

### D.2 Article IV §4.5 (lines 95–97)

```diff
-**4.5** BTC and ETH options are the strategy universe. Perpetual futures may be
-used only as reference pricing or synthetic delta hedge, never as a standalone
-directional strategy.
+**4.5 (1) — OPTION UNIVERSE.** The option strategy universe is the
+**verified-chain register** in Annex A. An underlying is eligible only if the
+venue lists a live, operational, two-sided European option chain on it and the
+owner has pinned it in Annex A. At ratification Annex A contains `BTC` and
+`ETH`; `XAUT` is deferred. An underlying that is not in Annex A is not
+tradable, regardless of what the venue lists.
+
+**4.5 (2) — PERPETUAL ROLE.** A perpetual future may be used only
+(a) as reference pricing, or (b) as a hedge leg of an option parent in Annex A,
+sized to reduce net delta toward zero. A perpetual may never be the sole
+instrument of a parent trade, never carry a directional thesis, and never
+constitute a standalone carry or basis book. Funding paid or received on a
+permitted hedge leg accrues to the parent trade's net realised P&L and to no
+separate ledger account.
+
+**4.5 (3) — SETTLEMENT AND EXERCISE.** Option contracts are European,
+cash-settled at the venue's published expiry for that instrument. Settlement is
+never assumed from a fixed clock time.
+
+**4.5 (4) — NO IMPLIED EXPANSION.** Being listed on the venue, appearing in a
+watchlist, or passing a liquidity test never by itself authorises a contract.
+Authorisation is the conjunction of Annex A and §4.6.
```

### D.3 New Article IV §4.6 and §4.7 (insert after §4.5)

```markdown
**4.6 — LIQUIDITY GATE.** No candidate may reach the Sentinel or the matcher
unless every leg passes the frozen Liquidity Gate in `RISK_MANAGEMENT.md` §2B:

```text
L-1  listed, operational, expiry beyond the 15-minute settlement buffer
L-2  two-sided quote present, with top-of-book size >= required quantity
L-3  quoted spread <= 5 bps of the underlying index
L-4  L2 depth covers the required quantity inside mid +/- 5 bps
L-5  expiry 24h turnover >= 1,000,000 USD and OI >= 250,000 USD
L-6  leg OI >= 50,000 USD, or >= 25% of the parent's L_max notional
L-7  perpetual: 24h turnover >= 5,000,000 USD, OI >= 1,000,000 USD,
     spread <= 5 bps, |funding_8h| <= 0.05%
```

A leg that cannot be measured fails closed. The Gate is declarative and
pre-trade: it selects contracts, it never sizes, scores or orders them. Its
numeric thresholds are frozen in `RISK_MANAGEMENT.md`; changing one is an owner
amendment to that document and a re-pin, not a configuration change.

**4.7 — UNIVERSE IMMUTABILITY AT RUNTIME.** The universe may change only by an
owner amendment to Annex A followed by `make pin`. No environment variable,
database row, feed message, score, diagnostic, service flag or runtime state may
add, remove or substitute an underlying or contract class. A boot that finds
Annex A inconsistent with the code's accepted underlyings fails closed.
```

### D.4 Article IX §9.2 (lines 203–204)

```diff
-**9.2** Trades are governed by dynamic **08:00 UTC (13:30 IST)** Delta Exchange
-settlement expiries and the mandatory maximum holding horizon below.
+**9.2** Trades are governed by the venue's published settlement expiry for the
+specific instrument and by the mandatory maximum holding horizon below. At
+ratification Delta Exchange India settles BTC and ETH options at **12:00 UTC
+(17:30 IST)** and XAUT options at **16:00 UTC**; the value is read from the
+instrument's own `expiry_at`, never assumed from a fixed clock time.
```

### D.5 Schedule A (lines 255–266)

```diff
 | `DATABASE_SCHEMA.md` | Canonical DDL and frozen ledger contracts |
-| `DECISIONS.md` | ADR-001 to ADR-010 |
+| `DECISIONS.md` | ADR-001 to ADR-012 |
+| `ANNEX A` (this document) | Verified instrument universe register |
```

### D.6 Schedule B (append three rows)

```diff
 | IX | Family horizon table; settlement buffer; expiry guard |
 | X | Power guard, zero-socket check, port pin |
+| IV §4.5 | Annex A register check at boot; underlying allowlist parity test |
+| IV §4.6 | Liquidity Gate unit tests; resolver rejects an ungated leg |
+| IV §4.7 | Manifest pin; no runtime universe-write path |
```

### D.7 New Annex A (append after Schedule B)

```markdown
## ANNEX A — VERIFIED INSTRUMENT UNIVERSE REGISTER

**Register version:** `A-1.0`
**Ratified:** 2026-11-19 (with amendment 1.3.0)
**Evidence:** `DOC-SW-AUDIT-001`
**Rule:** a symbol is tradable only if it appears in A.1 or A.2 with a passing
Liquidity Gate result. A.3 is explicitly not authorised.

### A.1 Option underlyings (European, cash-settled)

| Underlying | Chain | Expiries verified | Front-expiry 24h turnover (USD) | Front OI (USD) | Gate |
|---|---|---:|---:|---:|---|
| BTC | `C-BTC-*`, `P-BTC-*` | 7 | 1,742,479,668 | 520,481,985 | PASS |
| ETH | `C-ETH-*`, `P-ETH-*` | 7 | 302,089,473 | 145,992,966 | PASS |

### A.2 Perpetual hedge underlyings

| Underlying | Venue symbol | 24h turnover (USD) | OI (USD) | Spread (bps) | Gate |
|---|---|---:|---:|---:|---|
| BTC | `BTCUSD` | 1,354,406,801 | 48,512,821 | 0.08 | PASS |
| ETH | `ETHUSD` | 573,275,652 | 28,103,982 | 0.28 | PASS |
| SOL | `SOLUSD` | 99,970,528 | 14,507,034 | 1.49 | PASS |
| XRP | `XRPUSD` | 10,992,678 | 2,796,386 | 2.06 | PASS |

Hedge use only, per §4.5(2). No standalone perp thesis is authorised.

### A.3 Listed but NOT authorised

| Underlying | Venue symbol | 24h turnover (USD) | Reason |
|---|---|---:|---|
| XAUT | `XAUTUSD` + options | — | options chain exists but is outside the watchlist; spread 373 bps of premium; deferred |
| DOGE | `DOGEUSD` | 1,717,270 | fails L-7 turnover |
| BNB | `BNBUSD` | 1,319,344 | fails L-7 turnover |
| HYPE | `HYPEUSD` | 521,187 | fails L-7 turnover/OI |
| AVAX | `AVAXUSD` | 514,482 | fails L-7 turnover, 8.55 bps spread |
| PEPE | `1000PEPEUSD` | 405,831 | fails L-7 turnover |
| ADA | `ADAUSD` | 383,741 | fails L-7 turnover, 13.08 bps spread |
| SUI | `SUIUSD` | 71,796 | fails L-7 turnover |
| TRX | `TRXUSD` | 43,992 | fails L-7 turnover/OI |
| POL | `POLUSD` | 34,560 | fails L-7 turnover/OI |
| SHIB | `1000SHIBUSD` | 22,341 | fails L-7 turnover/OI, 7.84 bps spread |

`BTC_INR`, `ETH_INR`, `SOL_INR`, `XRP_INR` are spot only: no derivative exists
and spot is outside the engine. `USDTINR`, `USDCINR`, `USDCUSDT`, `BTCUSDC` and
`ETHBTC` are not listed on this venue.
```

### D.8 Closing line

```diff
-`1.2.0-LOCKED` is absolute until the next owner amendment.
+`1.3.0-LOCKED` is absolute until the next owner amendment.
```

---

## E. CONSOLIDATED REPLACEMENT TEXT FOR ARTICLE IV §4.5–§4.7

Paste-ready block, in the document's existing voice and numbering:

```markdown
**4.5** The strategy universe is governed by this Article and by the verified
register in Annex A.

**(1) Option universe.** An underlying is eligible for option strategies only if
the venue lists a live, operational, two-sided European chain on it and the
owner has pinned that underlying in Annex A. At ratification Annex A contains
`BTC` and `ETH`; `XAUT` is deferred and not authorised. A listed chain that is
absent from Annex A is not tradable.

**(2) Perpetual role.** A perpetual future may be used only as reference
pricing or as a hedge leg of an option parent from Annex A, sized to reduce net
delta toward zero. A perpetual may not be the sole instrument of a parent
trade, carry a directional thesis, or form a standalone carry or basis book.
Funding on a permitted hedge leg accrues to the parent trade's net realised P&L.

**(3) Settlement.** Options are European and cash-settled at the venue's
published expiry for that instrument. Settlement is read from `expiry_at`; no
fixed clock time is assumed.

**(4) No implied expansion.** Listing on the venue, inclusion in a watchlist, or
a passing liquidity test never authorises a contract. Authorisation is Annex A
AND §4.6.

**4.6** No candidate may reach the Sentinel or the matcher unless every leg
passes the frozen Liquidity Gate in `RISK_MANAGEMENT.md` §2B: instrument listed
and operational beyond the settlement buffer; two-sided quote with sufficient
top-of-book size; spread at or below 5 bps of the underlying index; L2 depth
covering the required quantity inside `mid ± 5 bps`; expiry turnover and open
interest above the frozen minima; leg open interest above the frozen minimum;
and, for perpetuals, the frozen turnover, open-interest, spread and funding
bounds. An unmeasurable leg fails closed. The Gate selects contracts; it never
sizes, scores or orders them. Its thresholds are frozen in `RISK_MANAGEMENT.md`
and change only by owner amendment.

**4.7** The universe may change only by an owner amendment to Annex A followed
by `make pin`. No environment variable, database row, feed message, score,
diagnostic, service flag or runtime state may add, remove or substitute an
underlying or contract class. A boot that finds Annex A inconsistent with the
code's accepted underlyings fails closed.
```

---

## F. APPLY / VERIFY / PIN SEQUENCE (DO NOT RUN BEFORE SIGN-OFF)

The order matters: documents first, then the generated migrations, then the
manifest, then the suite. `make pin` before `make docs` would pin a stale hash.

```bash
# 0. Confirm a clean, reviewed baseline
git status --short
make verify
make test

# 1. Edit the root document only, then mirror every root .md into docs/
#    (root files are the source; docs/ must stay byte-identical)
$EDITOR SANDWICH_CONSTITUTION.md
$EDITOR RISK_MANAGEMENT.md
$EDITOR MARKET_REGIMES.md
$EDITOR DATABASE_SCHEMA.md
make docs

# 2. Regenerate the migrations from DATABASE_SCHEMA.md (never hand-edit them)
make schema

# 3. Implementation lands with its tests BEFORE re-pinning
make test
python3 -m unittest discover -s tests/doctrine -v
#    pytest is not installed in this environment; if you install it:
#    pytest tests/doctrine -v

# 4. Re-pin the protected hashes and re-verify
make pin
make verify

# 5. Full gate
make test && make verify
```

Expected after step 3: all doctrine and unit tests pass; `make verify` fails
only on T-DOC-01 (hash drift) until step 4, which is the intended proof that the
pin is not silently accepted.

---

## G. SIGN-OFF BLOCK

| Field | Value |
|---|---|
| Owner | ______________________ |
| Amendment | `1.3.0-LOCKED` |
| Funding variant | `B-0` ☐ / `B-1` ☐ / `defer` ☐ |
| Annex A register | `A-1.0` ☐ approved / ☐ amended (attach) |
| Liquidity Gate thresholds | ☐ approved as frozen in `RISK_MANAGEMENT.md` §2B |
| Date | ______________________ |
| Manifest hash after `make pin` | ______________________ |

Until this block is completed, `1.2.0-LOCKED` remains the supreme law and the
universe remains BTC and ETH options with perps as reference and hedge only.
