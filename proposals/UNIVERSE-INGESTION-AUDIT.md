# SANDWICH — UNIVERSE INGESTION & LIQUIDITY AUDIT

**Document ID:** `DOC-SW-AUDIT-001`
**Status:** `EVIDENCE — NOT RATIFIED`
**Date:** 2026-11-19
**Venue:** Delta Exchange India (public read-only)
**Supersedes:** none

> This audit is evidence for an owner decision. It changes no frozen text, no
> migration and no code. Nothing here is a constitutional authority.

---

## 0. METHOD AND PROVENANCE

| Item | Value |
|---|---|
| REST endpoint | `https://api.india.delta.exchange` |
| Products call | `GET /v2/products` (default limit 3000) |
| Tickers call | `GET /v2/tickers` |
| Products returned | **1,323** (all `state=live`) |
| Venue snapshot stamp | `2026-11-18T17:57:40.540005968Z` (every ticker) |
| Local clock at capture | 2026-11-19 ~23:35 local |
| Machine-verifiable fields | `contract_type`, `underlying_asset.symbol`, `settlement_time`, `funding_method`, `quotes.best_bid/ask`, `turnover_usd`, `oi_value_usd`, `mark_iv`, `greeks` |
| Not machine-verifiable | exercise style (European/American). The API exposes no field for it; venue documentation states European, cash-settled. Treated as `VENUE-DOC` in this audit. |

**Clock caveat.** The venue ticker stamp is ~30 h behind the local machine
clock. All liquidity figures are one venue snapshot, not a rolling average.
They are sufficient to rank markets and to size a gate; they are not a
substitute for a 30-day liquidity history, which Sandwich is forbidden to keep
(Article II/III). This is a structural limit of this audit and is stated so no
future reader treats one snapshot as a durable fact.

**Basis caveat.** `turnover_usd` for options is the venue's published figure and
its notional/premium basis is not stated by the venue. It is used only for
*ranking* and for a *relative* gate, never for P&L.

---

## 1. VENUE INVENTORY

| Contract type | Count |
|---|---:|
| `call_options` | 535 |
| `put_options` | 515 |
| `perpetual_futures` | 261 |
| `move_options` | 8 |
| `spot` | 4 |
| **Total** | **1,323** |

Derivative underlyings with options: **BTC, ETH, XAUT** only.
Quoting/settling asset for every perpetual: **USD** (the adapter maps venue
`USD` to Sandwich `USDT`, `app/adapters/delta_client.py:230-236`).
Spot products: **BTC_INR, ETH_INR, SOL_INR, XRP_INR** only.

There is **no** USDT-quoted, USDC-quoted or INR-quoted derivative on this venue,
and **no** `ETHBTC` cross. The watchlist's `*USDT` pairs are Binance-style names;
the venue's equivalents are USD-quoted, USDT-margined contracts named `*USD`.

---

## 2. OPTION CHAINS (ALL VERIFIED EXPIRIES)

Only three underlyings list options. Every contract in the chain is live.

| Underlying | Contracts | Expiries | Settlement (UTC) |
|---|---:|---:|---|
| BTC | 642 | 7 | 12:00 |
| ETH | 312 | 7 | 12:00 |
| XAUT | 96 | 2 | 16:00 |

### 2.1 Per-expiry liquidity

`legs` = call+put contracts listed; `quoted` = legs with a two-sided quote;
`med spr (bps of premium)` = median `(ask-bid)/mid × 10⁴`.

**BTC**

| Expiry (UTC) | Legs | Strikes | 24h turnover (USD) | OI (USD) | Quoted | Med spr |
|---|---:|---:|---:|---:|---:|---:|
| 2026-11-20 12:00 (Fri, front) | 147 | 74 | 1,742,479,668 | 520,481,985 | 147 | 113 |
| 2026-11-21 12:00 (Sat) | 57 | 29 | 91,419,772 | 18,501,059 | 57 | 118 |
| 2026-11-22 12:00 (Sun) | 48 | 24 | 12,614,354 | 5,879,463 | 48 | 117 |
| 2026-11-27 12:00 (Fri) | 127 | 66 | 77,280,291 | 129,545,531 | 127 | 201 |
| 2026-12-04 12:00 | 63 | 32 | 8,255,163 | 10,540,919 | 63 | 114 |
| 2026-12-25 12:00 | 111 | 56 | 6,343,602 | 17,270,456 | 111 | 183 |
| 2027-01-29 12:00 | 89 | 47 | 5,598,259 | 7,039,347 | 89 | 117 |

**ETH**

| Expiry (UTC) | Legs | Strikes | 24h turnover (USD) | OI (USD) | Quoted | Med spr |
|---|---:|---:|---:|---:|---:|---:|
| 2026-11-20 12:00 (front) | 80 | 40 | 302,089,473 | 145,992,966 | 80 | 188 |
| 2026-11-21 12:00 | 30 | 15 | 17,393,193 | 8,432,434 | 30 | 163 |
| 2026-11-22 12:00 | 26 | 13 | 3,047,677 | 1,811,536 | 26 | 164 |
| 2026-11-27 12:00 | 62 | 32 | 13,417,256 | 22,671,269 | 62 | 254 |
| 2026-12-04 12:00 | 29 | 15 | 1,730,459 | 3,422,757 | 29 | 133 |
| 2026-12-25 12:00 | 48 | 24 | 2,452,804 | 5,808,967 | 48 | 159 |
| 2027-01-29 12:00 | 37 | 20 | 1,076,862 | 2,722,956 | 37 | 116 |

**XAUT** (outside the 30-asset watchlist)

| Expiry (UTC) | Legs | Strikes | 24h turnover (USD) | OI (USD) | Quoted | Med spr |
|---|---:|---:|---:|---:|---:|---:|
| 2026-11-20 16:00 | 68 | 34 | 72,523,132 | 23,052,174 | 68 | 373 |
| 2026-11-21 16:00 | 28 | 14 | 2,407,366 | 1,660,016 | 28 | 399 |

### 2.2 Strike ladders and the modal step `W`

Front expiry, window of ±5 strikes around ATM (the same window the resolver
uses, `pipeline.py:118-137`):

| Underlying | Spot | ATM | Modal gap `W` | Half-steps present |
|---|---:|---:|---:|---|
| BTC | 62,763.60 | 62,800 | **500** (34 of 74 gaps) | Yes — 200 and 100 near the money (62,400/62,500/62,600) |
| ETH | 1,772.03 | 1,770 | **50** (16 gaps) | Yes — 10 and 20 near the money |
| XAUT | 3,674.26 | 3,670 | **10** | Yes — 20 at the wings |

Consequence already handled in code: the modal (not the minimum) gap is
required, else every non-ATM leg targets an unlisted strike. The resolver's
`atm_strike_width` implements this correctly.

### 2.3 Front-expiry ATM band (BTC, strike step 200/500)

| Strike | Call turnover | Put turnover | OI (USD) | Call spr (bps) | Put spr (bps) |
|---:|---:|---:|---:|---:|---:|
| 62,400 | 2,348,900 | 7,038,427 | 997,142 | 59 | 83 |
| 62,500 | 3,169,455 | 9,857,248 | 2,183,454 | 51 | 78 |
| 62,600 | 3,195,985 | 8,702,418 | 930,572 | 56 | 73 |
| **62,800 (ATM)** | **5,155,868** | **14,213,291** | **1,257,853** | **67** | **80** |
| 63,000 | 14,568,900 | 34,702,257 | 3,848,533 | 82 | 56 |
| 63,200 | 9,838,254 | 8,841,036 | 1,355,346 | 103 | 110 |
| 63,400 | 7,240,799 | 13,351,590 | 1,545,937 | 99 | 107 |
| 64,000 | 32,958,667 | 13,748,286 | 5,571,411 | 235 | 118 |

ETH front-expiry spreads widen faster with distance from ATM (≈150-200 bps at
the money, 700-2,700 bps in the 1,830-1,880 call wing). Wings are quoted but
their premium-relative spread is not tradable at 1 lot without material
friction.

### 2.4 Spread measured against underlying notional

Premium-relative spread punishes cheap wings unfairly. Normalising the spread
by underlying notional (`(ask-bid)/spot × 10⁴`) is the stable execution metric:

| Underlying | n | min | p25 | median | p75 | max | ≤ 5 bps |
|---|---:|---:|---:|---:|---:|---:|---:|
| BTC front | 147 | 0.02 | 0.19 | 0.64 | 8.13 | 37.76 | 103/147 |
| ETH front | 80 | 0.06 | 1.07 | 2.26 | 9.59 | 54.74 | 48/80 |
| XAUT front | 68 | — | — | 1.36 | — | — | 42/68 |

This is the recommended basis for the Liquidity Gate (see §7.4).

---

## 3. PERPETUAL FUTURES

261 perpetuals, all `funding_method=mark_price`, funding every 8 hours
(00:00/08:00/16:00 UTC), all USD-quoted/settled, `notional_type=vanilla`.

### 3.1 The fourteen watchlist underlyings that have a perpetual

Sorted by 24h turnover. `spr` = `(ask-bid)/mid × 10⁴`. `funding 8h` is the
venue's per-interval rate in percent (0.01 = 0.01 % per 8 h).

| Venue symbol | Underlying | 24h turnover (USD) | OI (USD) | Spread (bps) | Funding 8h (%) | Annualised (%) | Max lev |
|---|---|---:|---:|---:|---:|---:|---:|
| BTCUSD | BTC | 1,354,406,801 | 48,512,821 | 0.08 | 0.008595 | 10.95 | 200× |
| ETHUSD | ETH | 573,275,652 | 28,103,982 | 0.28 | 0.000523 | 10.95 | 200× |
| SOLUSD | SOL | 99,970,528 | 14,507,034 | 1.49 | 0.010000 | 32.85 | 100× |
| XRPUSD | XRP | 10,992,678 | 2,796,386 | 2.06 | 0.010000 | 10.95 | 100× |
| DOGEUSD | DOGE | 1,717,270 | 532,594 | 5.12 | 0.010000 | 10.95 | 100× |
| BNBUSD | BNB | 1,319,344 | 279,661 | 0.34 | 0.008942 | 10.95 | 100× |
| HYPEUSD | HYPE | 521,187 | 216,175 | 0.29 | −0.002923 | 43.80 | 20× |
| AVAXUSD | AVAX | 514,482 | 368,078 | 8.55 | 0.010000 | 10.95 | 100× |
| 1000PEPEUSD | 1000PEPE | 405,831 | 40,910 | 0.80 | −0.002480 | 21.90 | 20× |
| ADAUSD | ADA | 383,741 | 160,244 | 13.08 | 0.010000 | 10.95 | 100× |
| SUIUSD | SUI | 71,796 | 389,681 | 2.80 | 0.010000 | 32.85 | 20× |
| TRXUSD | TRX | 43,992 | 22,594 | 0.97 | −0.018067 | 32.85 | 50× |
| POLUSD | POL | 34,560 | 59,779 | 3.71 | −0.007939 | 43.80 | 50× |
| 1000SHIBUSD | 1000SHIB | 22,341 | 58,532 | 7.84 | −0.015902 | 21.90 | 20× |

### 3.2 The liquidity cliff

There is a 6.4× gap in turnover between XRPUSD (11.0 M) and DOGEUSD (1.72 M),
then a long tail down to 22 k. Only **four** contracts clear 5 M/day and 1 M
OI with a sub-5 bps spread: **BTC, ETH, SOL, XRP**.

That cliff is the single most important number in this audit. A 50-trade/day,
1-lot engine adding ten 20 k-1.7 M/day markets would spend its friction budget
on dead books. Header-tier symbols on a Binance watchlist are not
header-tier liquidity on this venue.

---

## 4. THE 30-ASSET DISPOSITION

`OPTIONS+PERP` = both derivative forms; `PERP ONLY` = perpetual, no chain;
`SPOT ONLY` = INR spot, no derivative; `NOT LISTED` = no instrument of any kind.

| # | Watchlist | Status on Delta India | Venue symbol(s) | 24h turnover (USD) | Note |
|---:|---|---|---|---:|---|
| 1 | BTCINR | SPOT ONLY | `BTC_INR` | 9,756 | ₹ pair, no INR derivative |
| 2 | USDTINR | NOT LISTED | — | — | no USDT/INR market |
| 3 | ETHINR | SPOT ONLY | `ETH_INR` | 7,805 | ₹ pair |
| 4 | SOLINR | SPOT ONLY | `SOL_INR` | 3,476 | ₹ pair; USD perp is separate |
| 5 | XRPINR | SPOT ONLY | `XRP_INR` | 1,699 | ₹ pair |
| 6 | SHIBINR | NOT LISTED | — | — | only `1000SHIBUSD` perp |
| 7 | DOGEINR | NOT LISTED | — | — | only `DOGEUSD` perp |
| 8 | TRXINR | NOT LISTED | — | — | only `TRXUSD` perp |
| 9 | PEPEINR | NOT LISTED | — | — | only `1000PEPEUSD` perp |
| 10 | ADAINR | NOT LISTED | — | — | only `ADAUSD` perp |
| 11 | BNBINR | NOT LISTED | — | — | only `BNBUSD` perp |
| 12 | POLINR | NOT LISTED | — | — | only `POLUSD` perp |
| 13 | USDCINR | NOT LISTED | — | — | no USDC market at all |
| 14 | AVAXINR | NOT LISTED | — | — | only `AVAXUSD` perp |
| 15 | SUIINR | NOT LISTED | — | — | only `SUIUSD` perp |
| 16 | BTCUSDT | PERP ONLY (name differs) | `BTCUSD` | 1,354,406,801 | USD-quoted, USDT-margined |
| 17 | ETHUSDT | PERP ONLY (name differs) | `ETHUSD` | 573,275,652 | as above |
| 18 | SOLUSDT | PERP ONLY (name differs) | `SOLUSD` | 99,970,528 | as above |
| 19 | BTCUSD | **OPTIONS+PERP** | `BTCUSD`, `C-*/P-BTC-*` | 1,354,406,801 + 1.94 B options | full chain, 7 expiries |
| 20 | XRPUSDT | PERP ONLY (name differs) | `XRPUSD` | 10,992,678 | as above |
| 21 | USDCUSDT | NOT LISTED | — | — | — |
| 22 | BTCUSDC | NOT LISTED | — | — | — |
| 23 | ETHUSD | **OPTIONS+PERP** | `ETHUSD`, `C-*/P-ETH-*` | 573,275,652 + 341 M options | full chain, 7 expiries |
| 24 | DOGEUSDT | PERP ONLY (name differs) | `DOGEUSD` | 1,717,270 | as above |
| 25 | BNBUSDT | PERP ONLY (name differs) | `BNBUSD` | 1,319,344 | as above |
| 26 | ETHBTC | NOT LISTED | — | — | no cross pair |
| 27 | HYPEUSDT | PERP ONLY (name differs) | `HYPEUSD` | 521,187 | as above |
| 28 | TRXUSDT | PERP ONLY (name differs) | `TRXUSD` | 43,992 | as above |
| 29 | PEPEUSDT | PERP ONLY (1000×) | `1000PEPEUSD` | 405,831 | contract unit is 1000 PEPE |
| 30 | SUIUSDT | PERP ONLY (name differs) | `SUIUSD` | 71,796 | as above |

**Tallies.** 2 with options (BTC, ETH — both also have a perp); 10 additional
perp-only assets; 4 spot-only INR pairs; 14 not listed in the requested form.
**Zero altcoin option chains exist** — no SOL, XRP, BNB, DOGE, AVAX, SUI, HYPE,
PEPE, SHIB, TRX, ADA or POL options on this venue. The audit's answer to "which
altcoins have listed options" is **none**, and that cannot be amended into
existence: it is a venue fact.

---

## 5. CODEBASE INGESTION STATE

### 5.1 What is ingested

| Fact | Evidence |
|---|---|
| Adapter admits only BTC/ETH | `app/adapters/delta_client.py:47` `UNDERLYINGS = frozenset({"BTC", "ETH"})` |
| Non-BTC/ETH products are silently dropped, not errored | `fetch_products` catches `NormalizationError` and continues, `delta_client.py:508-512` |
| Orchestrator feed is two symbols | `app/main.py:24` `MARKET_SYMBOLS = ("BTCUSD", "ETHUSD")` |
| Only BTC/ETH spot is resolved for ATM reference | `app/orchestrator.py:526-530` |
| Bootstrap refuses other underlyings | `app/engine/bootstrap.py:274`, `:327-329` |
| Matcher and Sentinel refuse other underlyings | `app/engine/matcher.py:21`, `app/domain/sentinel.py:20` |
| DB rejects other underlyings | `DATABASE_SCHEMA.md:78`, `:101` CHECK constraints |
| Live DB holds only BTC/ETH | `instruments`: BTC 328 CALL / 314 PUT / 1 PERP; ETH 159 CALL / 153 PUT / 2 PERP |
| Zero trades ever dispatched | `orders=0`, `positions=0`, `risk_events=0` |
| Zero non-BTC/ETH signals | none can exist: no altcoin instrument row, no altcoin candle ring |

A live check of the adapter against the venue returns **957** normalized
instruments, all BTC/ETH, from the 1,323 products offered. Universe expansion is
therefore not a configuration change; it is a code + schema + doctrine change.

### 5.2 Incidental defects found during the audit

| ID | Defect | Impact |
|---|---|---|
| D-01 | `_underlying()` uses `text.startswith(candidate)` (`delta_client.py:212-219`). `ETHFIUSD` normalizes to underlying `ETH` and is stored as `ETH` `PERP`. Confirmed: the live DB has **2** ETH PERPs, not 1. | Latent. Harmless today because the resolver requires `expiry_at NOT NULL`. Becomes a live mis-routing risk the moment perps are tradable. Exact-symbol mapping is mandatory before any perp expansion. |
| D-02 | The `instruments` INSERT is one transaction with no per-row isolation (`orchestrator.py:568-590`). One constraint violation rolls back the whole sync and returns silently. | With the current CHECK, adding any altcoin product would abort the entire instrument cache rather than skipping one row. |
| D-03 | `Ticker` carries no `turnover_usd`, `oi_value_usd` or quote-size fields (`delta_client.py:110-119`). | An OI/turnover Liquidity Gate is **not implementable** without extending the adapter. Spread and depth gates are implementable today. |
| D-04 | The resolver defaults `R_plan` to `L_max` when no planned stop is supplied (`pipeline.py:360-362`), and `orchestrator.py:222` never supplies one. | Every live candidate has `R_plan ≡ R_contract`, so the R-multiple degenerates to `PnL / L_max`. The `0 < R_plan ≤ R_contract` invariant is enforced, but "hard technical stop" is not actually derived anywhere. |

---

## 6. LIQUIDITY FILTERING AUDIT (`app/engine/pipeline.py`)

### 6.1 What the resolver requires

`ForwardProposalResolver` loads instruments with only three predicates
(`pipeline.py:158-166`):

```sql
WHERE is_active = 1 AND expiry_at IS NOT NULL AND expiry_at > :now
ORDER BY underlying, expiry_at, strike_price_micro_usdt
```

For each leg it then requires (`pipeline.py:302-339`):

1. the exact `(expiry, CALL|PUT, strike)` row exists;
2. a ticker exists for that symbol;
3. an L2 book exists, **or** a synthetic one-level book can be built from the
   ticker (`_quote_book`, `pipeline.py:259-273`);
4. `book.validate()` passes;
5. multiplier and lot size are positive.

### 6.2 What is absent

There is **no** minimum volume, **no** minimum open interest, **no** maximum
spread, **no** minimum quote size, **no** expiry-level liquidity check and
**no** rejection of a one-contract-wide quote. A strike with a single 1-lot
quote on each side is a valid candidate. The only economic protection is
*pricing*: the matcher walks the book, charges half-spread plus a 20 bps floor
(`matcher.py:102-109`, `:245-270`) and applies an illiquidity step beyond the
quoted quantity. That prevents free fills; it does **not** prevent selecting a
dead strike and paying the friction.

Oracle state is a single underlying index (`oracle_state.index_price_micro_usdt`,
`pipeline.py:290`) overwritten by the first ticker found for the underlying
(`:291-295`). In a multi-underlying world this becomes wrong unless the oracle
is per-underlying (Gate 7 depends on it).

### 6.3 The only current band selection

`_sync_instruments` keeps the **nearest expiry** per underlying and **ATM ± 5
strikes** (`orchestrator.py:546-560`). That is a width window, not a liquidity
filter: an 11-strike band can contain strikes with zero OI and 30 bps spreads.

### 6.4 Recommended gate (to be frozen in `RISK_MANAGEMENT.md` §2B)

Design principles: gate on *execution cost*, not on premium-relative spread;
require the venue fields the adapter can actually obtain; fail closed.

| Gate | Condition | Basis |
|---|---|---|
| L-1 listed | contract is `live` and `operational`, `expiry_at > now + 15 min` | venue state |
| L-2 two-sided | `best_bid > 0`, `best_ask > best_bid`, `bid_size ≥ Q`, `ask_size ≥ Q` | `quotes.*` |
| L-3 notional spread | `(ask-bid)/index ≤ 5 bps` | measured in §2.4; keeps 70 % of BTC and 60 % of ETH front legs |
| L-4 depth | L2 book covers `Q` within `mid ± 5 bps`; else reject (no ticker fallback for selection) | `l2_updates` |
| L-5 expiry | expiry-level 24h turnover ≥ **1,000,000 USD** and OI ≥ **250,000 USD** | §2.1; excludes BTC Dec/Jan and ETH far dates |
| L-6 OI | leg OI ≥ **50,000 USD** or ≥ 25 % of the parent's `L_max` notional, whichever is lower | §2.4 grid; blocks dead wings |
| L-7 perp | 24h turnover ≥ **5,000,000 USD**, OI ≥ **1,000,000 USD**, spread ≤ **5 bps**, `|funding_8h| ≤ 0.05 %` | §3.2 cliff |

L-1..L-4 and L-6 are implementable with today's adapter **except** L-3/L-4 need
per-venue index, which `Ticker.index_price_micro_usdt` already provides. L-5 and
L-7 require adding `turnover_usd` and `oi_value_usd` to `Ticker` (defect D-03).

Effect at the front BTC expiry with L-3 + L-6 (≥ 50 k OI): **47 of 147 legs**
survive; ETH: **14 of 80**. Both are ample for ATM-centred defined-risk
structures and exclude the untradable tail. Wings needed by STRAT-17/18/19 would
be skipped rather than filled at 30-55 bps.

---

## 7. STRATEGY MECHANISM COVERAGE (STRAT-01 … STRAT-20)

Registry source: `app/domain/strategies.py`; spec: `STRATEGY_SPECIFICATION.md`
(there is no `STRATEGY_CATALOGUE.md` in this repository — the register lives in
the specification and the code).

### 7.1 Defined-risk option spreads — **SUPPORTED (12 of 20)**

| Structure | Strategies | `L_max` kind | Risk bounded |
|---|---|---|---|
| Bull put credit spread | STRAT-05 | `CREDIT_WIDTH` | Yes, width − credit |
| Bear call credit spread | STRAT-06 | `CREDIT_WIDTH` | Yes |
| Iron condor | STRAT-07 | `CREDIT_CONDOR` | Yes, wider wing |
| Iron butterfly | STRAT-08 | `CREDIT_WIDTH` | Yes |
| Broken-wing butterfly | STRAT-11 | `CREDIT_WIDTH` | Yes |
| Calendar / diagonal | STRAT-14 | `DEBIT` | Yes, debit |
| Debit verticals | STRAT-03, STRAT-04, STRAT-16 | `DEBIT` | Yes |
| Ratio backspreads | STRAT-17, STRAT-18 | `CREDIT_RATIO` | Yes, bounded ratio |
| Band-reversion fly | STRAT-19 | `DEBIT` | Yes |

These need **only** a deeper chain, not new maths. They are all leg-offset
templates around ATM with a modal `W`, so they port to ETH unchanged and to any
future chain that passes L-1..L-6.

### 7.2 Delta-neutral funding / basis arbitrage — **NOT SUPPORTED (0 of 20)**

No strategy's leg set contains a perpetual. `LegTemplate` only admits
`CALL`/`PUT` (`strategies.py:56`); `OrderLeg` only admits `CALL`/`PUT`
(`matcher.py:140`); the resolver only loads rows with `expiry_at NOT NULL`.
Article IV §4.5 explicitly forbids perps as a standalone directional strategy and
permits them only as reference pricing or synthetic delta hedge.

A perp-only funding/basis book is therefore **constitutionally and
technically absent**. Adding it is not a §4.5 wording tweak:

- §4.1 fixes "exactly 20 strategies"; a 21st changes Article V's
  `20 × 6 = 120` buckets to 126 and the seeded-bucket invariant;
- §4.2 requires a distinct payoff curve; a funding carry has a linear, unbounded-
  tail profile that needs its own `L_max` definition;
- the Sentinel's Gate 4 (net delta) and Gate 7 (vega + oracle) assume option
  Greeks; a perp-only book has no vega and a different margin path.

### 7.3 Systematic trend-following — **SUPPORTED, OPTION-ONLY (6 of 20)**

STRAT-01/02 (long call/put), STRAT-03/04 (debit verticals), STRAT-12/13 (VWAP
pullback/rejection), STRAT-16 (squeeze breakout). Hard boundaries exist
structurally: `risk_bounds` raises unless `0 < R_plan ≤ R_contract < ∞`
(`strategies.py:211-220`). But see defect D-04: `R_plan` is never derived from a
technical stop; it defaults to `L_max`, so the "hard stop" is the max-loss bound,
not a market stop. Any expansion should fix this before claiming a trend
mechanism.

### 7.4 Coverage conclusion

| Mechanism | Registered today | Tradable today | What the amendment can do |
|---|---|---|---|
| Defined-risk spreads | 12/20 | BTC, ETH | Extend to any chain passing L-1..L-6 (today: none new) |
| Funding / basis arb | 0/20 | none | Requires Article IV + V change, new engine module, new Gate 8 |
| Trend-following | 6/20 | BTC, ETH options | Add perp trend only via the Article IV/V change; fix D-04 first |

---

## 8. FINDINGS REGISTER

| ID | Finding | Severity |
|---|---|---|
| F-01 | Zero altcoin option chains exist on Delta India. Options: BTC, ETH, XAUT only. | Blocking for the options half of the request |
| F-02 | 14 of 30 watchlist assets have a perpetual; 10 are not listed; 4 are spot-only INR pairs. | Informational |
| F-03 | Only BTC, ETH, SOL, XRP clear 5 M/day + 1 M OI + 5 bps. The rest sit on a 6.4× liquidity cliff. | Blocking for broad perp expansion |
| F-04 | `*USDT` watchlist names do not exist; the venue lists USD-quoted, USDT-margined `*USD` contracts. | Mapping required, not a market |
| F-05 | No INR derivative exists. INR crypto exposure is spot-only with 1.7-9.8 k USD/day. | Informational |
| F-06 | `pipeline.py` enforces no OI, turnover, spread or size gate. Selection is band-only (ATM ± 5). | High — the Liquidity Gate must be new code |
| F-07 | The adapter exposes no OI/turnover, so L-5/L-7 cannot be enforced without extending `Ticker`. | High — prerequisite |
| F-08 | `_underlying()` prefix matching files `ETHFIUSD` as `ETH`. Live DB already shows 2 ETH PERPs. | High before perp trading |
| F-09 | `R_plan` defaults to `L_max`; no technical stop is derived. | Medium |
| F-10 | The venue settles BTC/ETH options at **12:00 UTC** and XAUT at **16:00 UTC**. The Constitution (§9.2), AGENTS.md, schema §2.3 and `horology.py` docstring say **08:00 UTC**. | Medium — factual drift; code is data-driven so no wrong exit occurs, but the frozen text is wrong |
| F-11 | Schedule A of the Constitution lists `ADR-001 to ADR-010`; the register is at ADR-012. | Low |
| F-12 | A funding/basis strategy cannot be added by amending §4.5 alone: §4.1, §4.2, Article V and Gates 4/7 all constrain it. | Blocking — owner decision |

---

## 9. WHAT THIS MEANS FOR THE AMENDMENT

1. **The options universe cannot grow today.** No verified altcoin chain exists.
   The amendment should authorise a *procedure* (verified-chain register +
   Liquidity Gate) and pin the register at `{BTC, ETH}` now, with XAUT deferred.
2. **The perp universe can grow, but only to four symbols** under any defensible
   gate. Ten more are listed but are not tradable at Sandwich's cost model.
3. **A Liquidity Gate is the real deliverable.** It is new code, not a wording
   change, and it is the only thing that stops simulated fills on dead strikes.
4. **Funding arbitrage is a separate constitutional decision**, not a §4.5 edit.
   The draft presents both variants for owner sign-off.
