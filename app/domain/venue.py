"""Venue capability discovery, instrument eligibility and the capability matrix.

This module separates four concerns that the engine must not conflate:

1. **discovery** — what the public venue metadata actually lists;
2. **eligibility** — whether an instrument is authorised and structurally
   executable by this paper engine (class, underlying, settlement, expiry,
   tick, lot, multiplier);
3. **capability reporting** — what is VERIFIED AVAILABLE, IMPLEMENTED, or NOT
   AVAILABLE, so the UI and the operator never infer availability from a
   concept;
4. **instrument selection** — a deterministic preference order per strategy.

Nothing here invents a symbol, a price or a fill. A product that is not in the
venue payload is reported as absent.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from app.domain import universe

UTC = dt.timezone.utc

# Classes the engine can execute in paper. Discovery is broader than authorisation.
IMPLEMENTED_CLASSES = ("OPTION", "PERP", "FUTURE", "SPOT")
VERIFIED = "VERIFIED_AVAILABLE"
IMPLEMENTED = "IMPLEMENTED"
NOT_AVAILABLE = "NOT_AVAILABLE"
NOT_AUTHORISED = "NOT_AUTHORISED"


class VenueError(ValueError):
    """Invalid venue metadata or eligibility input."""


@dataclass(frozen=True)
class Capability:
    """One (class, underlying) row of the venue capability matrix."""

    instrument_class: str
    underlying: str
    available: bool
    implemented: bool
    authorised: bool
    symbols: Tuple[str, ...] = ()
    note: str = ""
    exchange: str = ""

    @property
    def status(self) -> str:
        if not self.available:
            return NOT_AVAILABLE
        if not self.authorised:
            return NOT_AUTHORISED
        if not self.implemented:
            return "AVAILABLE_NOT_IMPLEMENTED"
        return IMPLEMENTED

    def as_dict(self) -> Dict[str, object]:
        return {
            "instrument_class": self.instrument_class,
            "exchange": self.exchange,
            "underlying": self.underlying,
            "available": self.available,
            "implemented": self.implemented,
            "authorised": self.authorised,
            "symbols": list(self.symbols),
            "status": self.status,
            "note": self.note,
        }


def _underlying_of(spec: Any) -> str:
    value = getattr(spec, "underlying", "") or ""
    matched = universe.normalize_underlying(value)
    return matched or str(value)


def _class_of(spec: Any) -> Optional[str]:
    return universe.instrument_class(getattr(spec, "instrument_type", ""))


def capability_matrix(products: Sequence[Any],
                      now: Optional[dt.datetime] = None
                      ) -> Dict[str, object]:
    """Build the venue capability matrix from public product metadata.

    ``products`` are ``delta_client.InstrumentSpec`` values (or objects with
    the same attributes). No network call is made here.
    """
    current = now or dt.datetime.now(UTC)
    if current.tzinfo is None:
        current = current.replace(tzinfo=UTC)
    by_class: Dict[str, List[Any]] = {}
    for spec in products:
        klass = _class_of(spec)
        if klass is None:
            continue
        by_class.setdefault(klass, []).append(spec)

    def live_option(spec: Any) -> bool:
        expiry = getattr(spec, "expiry_at", None)
        if not expiry:
            return False
        try:
            at = dt.datetime.fromisoformat(str(expiry).replace("Z", "+00:00"))
        except ValueError:
            return False
        if at.tzinfo is None:
            at = at.replace(tzinfo=UTC)
        return at > current

    rows: List[Capability] = []
    for klass in IMPLEMENTED_CLASSES:
        items = by_class.get(klass, [])
        if klass == "OPTION":
            authorised_underlyings = universe.OPTION_UNDERLYINGS
        elif klass == "PERP":
            authorised_underlyings = universe.PERPETUAL_UNDERLYINGS
        elif klass == "FUTURE":
            authorised_underlyings = universe.PERPETUAL_UNDERLYINGS
        else:
            authorised_underlyings = universe.SPOT_UNDERLYINGS
        underlyings = set(universe.PERPETUAL_UNDERLYINGS)
        underlyings.update(_underlying_of(spec) for spec in items)
        exchanges = sorted({
            str(getattr(spec, "exchange", "DELTA_INDIA") or "DELTA_INDIA")
            for spec in items}) or ["DELTA_INDIA"]
        for exchange in exchanges:
            for underlying in sorted(underlyings):
                matching = [spec for spec in items
                            if _underlying_of(spec) == underlying
                            and (klass != "OPTION" or live_option(spec))
                            and str(getattr(spec, "exchange", "DELTA_INDIA"))
                            == exchange]
                rows.append(Capability(
                    instrument_class=klass,
                    underlying=underlying,
                    available=bool(matching),
                    implemented=klass in IMPLEMENTED_CLASSES,
                    authorised=(underlying in authorised_underlyings
                                and _class_authorised(klass)),
                    symbols=tuple(sorted({str(getattr(spec, "symbol", ""))
                                          for spec in matching
                                          if getattr(spec, "symbol", "")})),
                    note=_note_for(klass, underlying, bool(matching)),
                    exchange=exchange,
                ))

    cross = _cross_pair_status(products)
    return {
        "generated_at": current.strftime("%Y-%m-%dT%H:%M:%S.000Z"),
        "classes": list(IMPLEMENTED_CLASSES),
        "rows": [row.as_dict() for row in rows],
        "cross_pairs": cross,
        "spot_quote_currencies": sorted({
            str(getattr(spec, "quote_currency", "") or "")
            for spec in products
            if _class_of(spec) == "SPOT"
            and getattr(spec, "quote_currency", "")
        }),
    }


def _class_authorised(klass: str) -> bool:
    return klass in IMPLEMENTED_CLASSES


def _note_for(klass: str, underlying: str, available: bool) -> str:
    if klass == "OPTION" and underlying not in universe.OPTION_UNDERLYING_SET:
        return "Venue lists no option chain for this underlying."
    if klass == "SPOT" and not available:
        return "Venue lists no spot pair for this underlying."
    if klass == "PERP" and not available:
        return "Venue lists no perpetual for this underlying."
    if klass == "FUTURE" and not available:
        return "Venue lists no dated future for this underlying."
    if klass == "SPOT":
        return ("Venue spot is INR-quoted. Paper accounting converts the real "
                "INR book at the statutory USDT/INR reference rate and records "
                "the conversion; no synthetic symbol is created.")
    if klass == "PERP":
        return ("USDT-margined perpetual. Funding, initial/maintenance margin "
                "and mark/index prices come from public ticker metadata.")
    if klass == "FUTURE":
        return ("USDT-margined dated future. Settlement is the instrument's "
                "own expiry; no funding is charged.")
    return "Live European option chain."


def _cross_pair_status(products: Sequence[Any]) -> Dict[str, object]:
    """Report the two requested cross products honestly.

    The venue is checked by exact symbol, never by a conceptual expectation.
    A missing product is reported with the reason and the extension point.
    """
    symbols = {str(getattr(spec, "symbol", "")).upper() for spec in products}
    btceth = [symbol for symbol in symbols
              if symbol in ("BTCETH", "ETHBTC")]
    usdtinr = [symbol for symbol in symbols
               if symbol in ("USDTINR", "INRUSDT", "USDT_INR")]
    return {
        "BTCETH": {
            "status": VERIFIED if btceth else NOT_AVAILABLE,
            "symbols": sorted(btceth),
            "reason": ("" if btceth else
                       "No BTC/ETH cross pair is listed on Delta Exchange "
                       "India. The instrument resolver is class-aware, so a "
                       "future listing needs a register entry, not an engine "
                       "rewrite."),
        },
        "USDTINR": {
            "status": VERIFIED if usdtinr else NOT_AVAILABLE,
            "symbols": sorted(usdtinr),
            "reason": ("" if usdtinr else
                       "No USDT/INR pair is listed. The statutory USDT/INR "
                       "reference rate remains the only conversion source; no "
                       "external FX call is made."),
        },
    }


@dataclass(frozen=True)
class InstrumentView:
    """Eligibility view of one stored instrument row."""

    symbol: str
    underlying: str
    instrument_type: str
    instrument_class: str
    settlement_currency: str
    quote_currency: str
    tick_size_micro_usdt: int
    strike_price_micro_usdt: Optional[int]
    lot_size: int
    contract_multiplier_e8: int
    expiry_at: Optional[str]

    def validate(self, now: Optional[dt.datetime] = None) -> None:
        if not self.symbol:
            raise VenueError("instrument symbol is required")
        if self.underlying not in universe.UNDERLYINGS:
            raise VenueError("unsupported underlying")
        if self.instrument_class not in IMPLEMENTED_CLASSES:
            raise VenueError("unsupported instrument class")
        if self.settlement_currency not in ("USDT", "INR"):
            raise VenueError("unsupported settlement currency")
        if self.tick_size_micro_usdt <= 0:
            raise VenueError("tick size must be positive")
        if self.lot_size <= 0:
            raise VenueError("lot size must be positive")
        if self.contract_multiplier_e8 <= 0:
            raise VenueError("contract multiplier must be positive")
        if self.instrument_class == "OPTION":
            if self.instrument_type not in universe.OPTION_TYPES:
                raise VenueError("option type must be CALL or PUT")
            if self.strike_price_micro_usdt is None or not self.expiry_at:
                raise VenueError("option requires strike and expiry")
            if self.underlying not in universe.OPTION_UNDERLYING_SET:
                raise VenueError("no authorised option chain for underlying")
            if now is not None and self.expiry_at:
                at = dt.datetime.fromisoformat(
                    str(self.expiry_at).replace("Z", "+00:00"))
                if at.tzinfo is None:
                    at = at.replace(tzinfo=UTC)
                if at <= now:
                    raise VenueError("option has expired")
        elif self.instrument_class == "FUTURE":
            if self.strike_price_micro_usdt is not None:
                raise VenueError("future must not carry a strike")
            if not self.expiry_at:
                raise VenueError("dated future requires an expiry")
            if now is not None:
                at = dt.datetime.fromisoformat(
                    str(self.expiry_at).replace("Z", "+00:00"))
                if at.tzinfo is None:
                    at = at.replace(tzinfo=UTC)
                if at <= now:
                    raise VenueError("future has expired")
        else:
            if self.expiry_at:
                raise VenueError("non-option must not carry an expiry")
            if self.strike_price_micro_usdt is not None:
                raise VenueError("non-option must not carry a strike")

    @property
    def is_cash_instrument(self) -> bool:
        return self.instrument_class == "SPOT"


def instrument_view(row: Any, now: Optional[dt.datetime] = None
                    ) -> InstrumentView:
    """Build and validate an ``InstrumentView`` from a stored row.

    ``row`` is a mapping with the instrument columns; missing optional columns
    default to ``USDT`` quote (options/perps) so old fixtures remain valid.
    """
    data = dict(row)
    klass = universe.instrument_class(data.get("instrument_type"))
    if klass is None:
        raise VenueError("unsupported instrument type")
    view = InstrumentView(
        symbol=str(data.get("instrument_symbol") or ""),
        underlying=str(data.get("underlying") or ""),
        instrument_type=str(data.get("instrument_type") or ""),
        instrument_class=klass,
        settlement_currency=str(data.get("settlement_currency") or "USDT"),
        quote_currency=str(data.get("quote_currency") or "USDT"),
        tick_size_micro_usdt=int(data.get("tick_size_micro_usdt") or 0),
        strike_price_micro_usdt=(
            None if data.get("strike_price_micro_usdt") is None
            else int(data["strike_price_micro_usdt"])),
        lot_size=int(data.get("lot_size") or 0),
        contract_multiplier_e8=int(data.get("contract_multiplier") or 0),
        expiry_at=(None if not data.get("expiry_at")
                   else str(data["expiry_at"])),
    )
    view.validate(now)
    return view


def preferred_classes(spec: Any) -> Tuple[str, ...]:
    """Return a strategy's execution-class preference order."""
    configured = getattr(spec, "execution_classes", None)
    if configured:
        return tuple(str(item).upper() for item in configured)
    return ("OPTION",)


def summarise(matrix: Mapping[str, object]) -> List[str]:
    """Human-readable one-line capability rows for logs and the UI."""
    lines = []
    for row in matrix.get("rows", []):
        if not isinstance(row, Mapping):
            continue
        lines.append("{0} {1}: {2}".format(
            row.get("instrument_class"), row.get("underlying"),
            row.get("status")))
    for key, value in (matrix.get("cross_pairs") or {}).items():
        if isinstance(value, Mapping):
            lines.append("{0}: {1}".format(key, value.get("status")))
    return lines


__all__ = [
    "UTC", "IMPLEMENTED_CLASSES", "VERIFIED", "IMPLEMENTED", "NOT_AVAILABLE",
    "NOT_AUTHORISED", "VenueError", "Capability", "capability_matrix",
    "InstrumentView", "instrument_view", "preferred_classes", "summarise",
]
