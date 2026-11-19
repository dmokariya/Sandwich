# SANDWICH — INSTRUMENT UNIVERSE AND CAPABILITY MATRIX

**Document ID:** `DOC-SW-UNIV-001`
**Version:** `2.0.0`
**Status:** `VERIFIED — PUBLIC VENUE METADATA, 2026-11-20`

This document records what Delta Exchange India actually lists, what Sandwich
authorises, and what is implemented. Availability is never inferred from a
concept. The capture source is the public `GET /v2/products` and
`GET /v2/tickers` payloads; the trimmed fixture used by tests is
`tests/fixtures/venue_capabilities_2026-11-20.json`.

---

## 1. WHAT THE VENUE LISTS

| Class | Underlyings | Settlement | Notes |
|---|---|---|---|
| European options | BTC, ETH, XAUT | USDT-margined (venue labels USD) | No SOL/XRP/altcoin option chain |
| Perpetual futures | 260+ symbols incl. BTC, ETH, SOL, XRP | USDT-margined | Funding every 8h |
| Spot | BTC_INR, ETH_INR, SOL_INR, XRP_INR | INR quoted | No crypto/USDT spot pair |

Verified metadata examples:

| Symbol | Type | Underlying | Multiplier | Tick | Taker |
|---|---|---|---|---|---|
| BTCUSD | PERP | BTC | 0.001 BTC | 0.5 USDT | 0.05% |
| ETHUSD | PERP | ETH | 0.01 ETH | 0.05 USDT | 0.05% |
| SOLUSD | PERP | SOL | 1 SOL | 0.0001 USDT | 0.05% |
| XRPUSD | PERP | XRP | 1 XRP | 0.0001 USDT | 0.05% |
| BTC_INR | SPOT | BTC | 1 BTC (venue), paper lot 1e-4 | 0.1 INR | 0.1% sell, 0 buy |
| BTC options | CALL/PUT | BTC | 0.001 BTC | 0.5 USDT | 0.03% |

Open interest, turnover, bid/ask and funding are read from `/v2/tickers`; they
are never defaulted to a permissive value.

---

## 2. CAPABILITY MATRIX

| Class | BTC | ETH | SOL | XRP | XAUT |
|---|---|---|---|---|---|
| OPTION | VERIFIED AVAILABLE / IMPLEMENTED | VERIFIED AVAILABLE / IMPLEMENTED | NOT AVAILABLE | NOT AVAILABLE | VERIFIED AVAILABLE / NOT AUTHORISED |
| PERP | VERIFIED AVAILABLE / IMPLEMENTED | VERIFIED AVAILABLE / IMPLEMENTED | VERIFIED AVAILABLE / IMPLEMENTED | VERIFIED AVAILABLE / IMPLEMENTED | AVAILABLE / NOT AUTHORISED |
| SPOT | VERIFIED AVAILABLE (INR) / IMPLEMENTED | VERIFIED AVAILABLE (INR) / IMPLEMENTED | VERIFIED AVAILABLE (INR) / IMPLEMENTED | VERIFIED AVAILABLE (INR) / IMPLEMENTED | NOT AVAILABLE |

`NOT AUTHORISED` means the venue lists the product but Annex A does not admit
it. It is not tradable and the matrix says so.

### Cross products

| Product | Status | Evidence |
|---|---|---|
| BTCETH / ETHBTC | **NOT AVAILABLE** | No such symbol in the 1,347-product payload |
| USDTINR / INRUSDT | **NOT AVAILABLE** | No such symbol; only the four crypto/INR spot pairs |

The instrument resolver is class- and underlying-aware, so a future listing
needs a register entry, a discovery row and a pin — not an engine rewrite.

---

## 3. WHAT IS IMPLEMENTED

### Options

- Discovery, live-chain selection around ATM, strike offsets in width units,
  expiry selection with a 15-minute settlement buffer.
- Full Liquidity Gate L-1…L-6 and bounded `L_max`/`R_plan`/`R_contract`.
- Multi-leg atomic paper fills from the public L2 book (ticker fallback).
- Expiry settlement at intrinsic; mandatory exit before expiry.

### Perpetuals

- Discovery and class eligibility; L-7 turnover, OI, spread, funding and
  top-of-book checks.
- Long and short directional parents; 50% initial margin (conservative paper
  default), maintenance/liquidation metadata.
- Funding at 00:00/08:00/16:00 UTC, accrued once and settled once.
- Mark/index oracle; stop/target/time exits.

### Spot

- Discovery; L-8 quote, spread, turnover and top-of-book checks.
- Long-inventory cash accounting: BUY debits notional, SELL credits proceeds,
  fees and GST exact, TDS reserve at close.
- Per-underlying paper lot in 1e-8 base units; venue minimum order is honoured.
- **Live status:** the venue's spot book is INR-quoted. The engine's paper
  ledger is USDT. A live INR quote must be converted at the statutory reference
  rate and recorded; until that conversion is wired into routing, a non-USDT
  spot candidate fails closed with
  `SPOT_QUOTE_CONVERSION_UNAVAILABLE`. The accounting path is implemented and
  covered by deterministic USDT-equivalent tests. This is a deliberate,
  visible limitation, not a synthetic symbol or fill.

---

## 4. EXTENSION POINTS

1. Add the underlying to `universe.py` (register, perp/spot symbol).
2. Widen the four register tables by regenerating migration 003.
3. Add the option chain only if the venue lists it and L-1…L-6 can measure it.
4. Capture and pin a new capability fixture.
5. Update Annex A and run `make pin`.
6. Add a strategy only by owner amendment; the register is exactly 20.

No runtime flag, database row, feed message or score can perform these steps.
