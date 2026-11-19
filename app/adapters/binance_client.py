"""Public, read-only Binance market-data adapter (spot and USDⓈ-M futures).

This adapter is deliberately separate from the Delta adapter. It exposes the
same normalized dataclasses (``InstrumentSpec``, ``Ticker``, ``Candle``,
``OrderBook``) so the opportunity engine and paper matcher do not learn a second
data model.

No signing, no credentials, no private route and no order submission exists.
Symbols are namespaced as ``BINANCE_SPOT:BTCUSDT`` or
``BINANCE_FUTURES:BTCUSDT`` so a venue change can never silently alias a Delta
instrument.
"""
from __future__ import annotations

import json
import random
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from app.adapters import delta_client as dc
from app.domain import universe

SPOT_BASE = "https://api.binance.com"
FUTURES_BASE = "https://fapi.binance.com"
SPOT = "BINANCE_SPOT"
FUTURES = "BINANCE_FUTURES"
EXCHANGES = (SPOT, FUTURES)
MICRO = 1_000_000
E8 = 100_000_000
MAX_BODY = 64 * 1024 * 1024
SYMBOL_RE = re.compile(r"^[A-Z0-9_]{2,40}$")
_SPOT_PATHS = frozenset({
    "/api/v3/exchangeInfo", "/api/v3/ticker/24hr", "/api/v3/klines",
    "/api/v3/depth", "/api/v3/ticker/price",
})
_FUTURES_PATHS = frozenset({
    "/fapi/v1/exchangeInfo", "/fapi/v1/ticker/24hr", "/fapi/v1/klines",
    "/fapi/v1/depth", "/fapi/v1/premiumIndex", "/fapi/v1/openInterest",
})


class BinanceError(dc.AdapterError):
    code = "BINANCE_ERROR"


def _path_ok(base: str, path: str) -> str:
    parsed = urllib.parse.urlsplit(path)
    if parsed.scheme or parsed.netloc:
        raise dc.ReadOnlyViolation("absolute URLs are not accepted")
    allowed = _SPOT_PATHS if base == SPOT_BASE else _FUTURES_PATHS
    if parsed.path not in allowed:
        raise dc.ReadOnlyViolation("route is not in the public read-only allowlist")
    return parsed.path


def _decimal(value: Any, field: str) -> Decimal:
    if isinstance(value, bool) or isinstance(value, float):
        raise dc.NormalizationError(
            "NORMALIZATION_ERROR", "{0} must be exact".format(field))
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise dc.NormalizationError(
            "NORMALIZATION_ERROR", "{0} is not numeric".format(field)) from exc


def _atomic(value: Any, scale: int, field: str) -> int:
    value = _decimal(value, field)
    if not value.is_finite():
        raise dc.NormalizationError(
            "NORMALIZATION_ERROR", "{0} is not finite".format(field))
    return int((value * scale).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _units(value: Any, field: str) -> int:
    """Base-asset quantity in 1e-8 units."""
    return max(0, _atomic(value, E8, field))


def _timestamp(value: Any) -> str:
    if isinstance(value, bool) or isinstance(value, float):
        raise dc.NormalizationError(
            "NORMALIZATION_ERROR", "timestamp must be exact")
    millis = int(value)
    import datetime as dt
    stamp = dt.datetime.fromtimestamp(millis / 1000, dt.timezone.utc)
    return stamp.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _filter(raw: Mapping[str, Any], kind: str) -> Mapping[str, Any]:
    for item in raw.get("filters") or ():
        if isinstance(item, Mapping) and item.get("filterType") == kind:
            return item
    return {}


def full_symbol(exchange: str, symbol: str) -> str:
    return "{0}:{1}".format(exchange, symbol)


def venue_symbol(symbol: str) -> str:
    return symbol.split(":", 1)[1] if ":" in symbol else symbol


def _quote_from_symbol(symbol: str) -> str:
    text = str(symbol).upper()
    if text.endswith("FDUSD"):
        return "FDUSD"
    if text.endswith("USDC"):
        return "USDC"
    if text.endswith("USDT"):
        return "USDT"
    if text.endswith("INR"):
        return "INR"
    return "USD"


def _instrument(exchange: str, raw: Mapping[str, Any],
                futures: bool) -> dc.InstrumentSpec:
    symbol = str(raw.get("symbol") or "")
    if not SYMBOL_RE.fullmatch(symbol):
        raise dc.NormalizationError(
            "NORMALIZATION_ERROR", "invalid Binance symbol")
    base = str(raw.get("baseAsset") or "")
    quote = str(raw.get("quoteAsset") or "USDT")
    if universe.normalize_underlying(base) is None:
        universe.register_asset(base, exchange)
    price = _filter(raw, "PRICE_FILTER")
    lot = _filter(raw, "LOT_SIZE")
    tick = _decimal(price.get("tickSize") or "0.01", "tickSize")
    step = _decimal(lot.get("stepSize") or "0.00000001", "stepSize")
    minimum = _decimal(lot.get("minQty") or step, "minQty")
    if tick <= 0 or step <= 0 or minimum <= 0:
        raise dc.NormalizationError(
            "NORMALIZATION_ERROR", "invalid Binance tick/lot metadata")
    contract_type = str(raw.get("contractType") or ("PERPETUAL" if futures else "SPOT"))
    supported_quotes = ("USDT", "USDC", "FDUSD", "USD", "INR")
    if quote not in supported_quotes:
        raise dc.NormalizationError(
            "NORMALIZATION_ERROR", "unsupported quote currency")
    if futures:
        if contract_type not in ("PERPETUAL", "CURRENT_QUARTER", "NEXT_QUARTER"):
            raise dc.NormalizationError(
                "NORMALIZATION_ERROR", "unsupported futures contract type")
        instrument_type = "PERP" if contract_type == "PERPETUAL" else "FUTURE"
        delivery = int(raw.get("deliveryDate") or 0)
        expiry = _timestamp(delivery) if instrument_type == "FUTURE" and delivery > 0 else None
        required = _decimal(raw.get("requiredMarginPercent") or "5", "margin")
        maintenance = _decimal(raw.get("maintMarginPercent") or "2.5", "maint")
        liquidation = _decimal(raw.get("liquidationFee") or "0", "liquidation")
        # Percent values -> fraction in 1e-8 units.
        initial_e8 = int((required / Decimal(100) * E8).quantize(Decimal("1")))
        maint_e8 = int((maintenance / Decimal(100) * E8).quantize(Decimal("1")))
        liquidation_e8 = int((liquidation * E8).quantize(Decimal("1")))
        # One quantity unit is 1e-8 base; the USDⓈ-M contract is linear.
        multiplier_e8 = 1
    else:
        instrument_type = "SPOT"
        expiry = None
        initial_e8 = maint_e8 = liquidation_e8 = 0
        multiplier_e8 = 1
    status = str(raw.get("status") or "UNKNOWN")
    return dc.InstrumentSpec(
        symbol=full_symbol(exchange, symbol),
        underlying=base,
        instrument_type=instrument_type,
        settlement_currency="USDT" if quote in ("USDT", "USDC", "FDUSD", "USD")
        else quote,
        tick_size_micro_usdt=_atomic(tick, MICRO, "tickSize"),
        strike_price_micro_usdt=None,
        lot_size=max(1, _units(step, "stepSize")),
        contract_multiplier=Decimal(multiplier_e8) / Decimal(E8),
        expiry_at=expiry,
        quote_currency=quote,
        exchange=exchange,
        base_currency=base,
        min_order_size=minimum,
        quantity_precision=int(raw.get("quantityPrecision") or 8),
        trading_status="operational" if status == "TRADING" else status.lower(),
        data_quality="VERIFIED" if status == "TRADING" else "UNVERIFIED",
        initial_margin_e8=initial_e8,
        maintenance_margin_e8=maint_e8,
        liquidation_fee_e8=liquidation_e8,
    )


def _ticker(exchange: str, raw: Mapping[str, Any], futures: bool,
            premium: Optional[Mapping[str, Any]] = None) -> dc.Ticker:
    symbol = str(raw.get("symbol") or "")
    if not SYMBOL_RE.fullmatch(symbol):
        raise dc.NormalizationError("NORMALIZATION_ERROR", "invalid symbol")
    last = _decimal(raw.get("lastPrice") or raw.get("price") or "0", "last")
    mark = _decimal((premium or {}).get("markPrice") or last, "mark")
    index = _decimal((premium or {}).get("indexPrice") or last, "index")
    bid = _decimal(raw.get("bidPrice") or last, "bid")
    ask = _decimal(raw.get("askPrice") or last, "ask")
    if mark <= 0:
        raise dc.NormalizationError("NORMALIZATION_ERROR", "mark must be positive")
    funding = (premium or {}).get("lastFundingRate")
    return dc.Ticker(
        symbol=full_symbol(exchange, symbol),
        mark_price_micro_usdt=_atomic(mark, MICRO, "mark"),
        index_price_micro_usdt=_atomic(index, MICRO, "index"),
        best_bid_micro_usdt=_atomic(bid, MICRO, "bid") if bid > 0 else None,
        best_ask_micro_usdt=_atomic(ask, MICRO, "ask") if ask > 0 else None,
        timestamp=_timestamp(raw.get("closeTime") or (premium or {}).get("time") or 0),
        turnover_24h_micro_usdt=(
            _atomic(raw.get("quoteVolume") or 0, MICRO, "quoteVolume")
            if raw.get("quoteVolume") is not None else None),
        open_interest_micro_usdt=None,
        bid_size_contracts=_units(raw.get("bidQty") or 0, "bidQty"),
        ask_size_contracts=_units(raw.get("askQty") or 0, "askQty"),
        funding_rate_e8=(
            _atomic(funding, E8, "funding") if funding is not None else None),
        exchange=exchange,
        quote_currency=_quote_from_symbol(symbol),
    )


class BinancePublicClient:
    """Read-only public client for one Binance market family."""

    def __init__(self, exchange: str = SPOT,
                 transport: Optional[Callable[[str], Any]] = None,
                 timeout: float = 8.0) -> None:
        if exchange not in EXCHANGES:
            raise dc.ReadOnlyViolation("unsupported Binance exchange")
        self.exchange = exchange
        self.base_url = SPOT_BASE if exchange == SPOT else FUTURES_BASE
        self._transport = transport
        self._timeout = timeout
        self.rejections: List[Dict[str, Any]] = []

    def get_json(self, path: str, params: Optional[Mapping[str, Any]] = None) -> Any:
        clean = _path_ok(self.base_url, path)
        url = self.base_url + clean
        if params:
            query = urllib.parse.urlencode(
                {k: v for k, v in params.items() if v is not None})
            if query:
                url += "?" + query
        if self._transport is not None:
            text = self._transport(url)
        else:
            text = None
            for attempt in range(4):
                try:
                    request = urllib.request.Request(
                        url, headers={"Accept": "application/json",
                                      "User-Agent": "Sandwich/2"})
                    with urllib.request.urlopen(
                            request, timeout=self._timeout) as response:
                        body = response.read(MAX_BODY + 1)
                    if len(body) > MAX_BODY:
                        raise dc.TransportError(
                            "TRANSPORT_ERROR", "response too large")
                    text = body.decode("utf-8", errors="replace")
                    break
                except urllib.error.HTTPError as exc:
                    retryable = exc.code == 429 or exc.code >= 500
                    if not retryable or attempt == 3:
                        raise dc.TransportError(
                            "TRANSPORT_ERROR",
                            "binance HTTP {0}".format(exc.code),
                            retryable=retryable) from exc
                    retry_after = exc.headers.get("Retry-After") \
                        if exc.headers is not None else None
                    try:
                        delay = float(retry_after) if retry_after else (
                            2 ** attempt + random.random() * 0.25)
                    except (TypeError, ValueError):
                        delay = 2 ** attempt
                    time.sleep(min(30.0, max(0.1, delay)))
                except (urllib.error.URLError, TimeoutError, OSError) as exc:
                    if attempt == 3:
                        raise dc.TransportError(
                            "TRANSPORT_ERROR", "binance request failed") from exc
                    time.sleep(min(8.0, 0.5 * (2 ** attempt) + random.random() * 0.1))
            if text is None:
                raise dc.TransportError("TRANSPORT_ERROR", "binance request failed")
        try:
            return json.loads(text, parse_float=Decimal)
        except (ValueError, TypeError) as exc:
            raise dc.ResponseError(
                "RESPONSE_ERROR", "invalid Binance JSON") from exc

    def fetch_products(self) -> Tuple[dc.InstrumentSpec, ...]:
        self.rejections = []
        if self.exchange == SPOT:
            payload = self.get_json("/api/v3/exchangeInfo")
            rows = payload.get("symbols") or ()
        else:
            payload = self.get_json("/fapi/v1/exchangeInfo")
            rows = payload.get("symbols") or ()
        out = []
        for raw in rows:
            if not isinstance(raw, Mapping):
                continue
            if str(raw.get("status")) != "TRADING":
                continue
            if self.exchange == SPOT and raw.get("isSpotTradingAllowed") is False:
                continue
            if self.exchange == SPOT and str(raw.get("quoteAsset")) not in (
                    "USDT", "USDC", "FDUSD", "USD"):
                self.rejections.append({
                    "exchange": self.exchange, "symbol": str(raw.get("symbol")),
                    "reason": "CROSS_QUOTE_NOT_AUTHORISED",
                    "quote_currency": str(raw.get("quoteAsset"))})
                continue
            try:
                out.append(_instrument(
                    self.exchange, raw, futures=self.exchange == FUTURES))
            except dc.AdapterError:
                continue
        return tuple(out)

    def fetch_tickers(self) -> Tuple[dc.Ticker, ...]:
        if self.exchange == SPOT:
            rows = self.get_json("/api/v3/ticker/24hr")
            out = []
            for raw in rows if isinstance(rows, list) else ():
                try:
                    if raw.get("symbol", "").endswith(("USDT", "USDC", "FDUSD")):
                        out.append(_ticker(self.exchange, raw, False))
                except dc.AdapterError:
                    continue
            return tuple(out)
        premium = self.get_json("/fapi/v1/premiumIndex")
        if isinstance(premium, Mapping):
            by_symbol = {premium.get("symbol"): premium}
        else:
            by_symbol = {item.get("symbol"): item for item in premium
                         if isinstance(item, Mapping)} if isinstance(
                             premium, list) else {}
        rows = self.get_json("/fapi/v1/ticker/24hr")
        out = []
        for raw in rows if isinstance(rows, list) else ():
            try:
                out.append(_ticker(
                    self.exchange, raw, True, by_symbol.get(raw.get("symbol"))))
            except dc.AdapterError:
                continue
        return tuple(out)

    def fetch_ticker(self, symbol: str) -> dc.Ticker:
        venue = venue_symbol(symbol)
        if not SYMBOL_RE.fullmatch(venue):
            raise dc.ReadOnlyViolation("invalid Binance symbol")
        if self.exchange == SPOT:
            raw = self.get_json("/api/v3/ticker/24hr", {"symbol": venue})
            return _ticker(self.exchange, raw, False)
        raw = self.get_json("/fapi/v1/ticker/24hr", {"symbol": venue})
        premium = self.get_json("/fapi/v1/premiumIndex", {"symbol": venue})
        return _ticker(self.exchange, raw, True, premium)

    def fetch_open_interest(self, symbol: str) -> int:
        venue = venue_symbol(symbol)
        raw = self.get_json("/fapi/v1/openInterest", {"symbol": venue})
        return _units(raw.get("openInterest") or 0, "openInterest")

    def fetch_orderbook(self, symbol: str, limit: int = 20) -> dc.OrderBook:
        venue = venue_symbol(symbol)
        if not SYMBOL_RE.fullmatch(venue):
            raise dc.ReadOnlyViolation("invalid Binance symbol")
        path = "/api/v3/depth" if self.exchange == SPOT else "/fapi/v1/depth"
        raw = self.get_json(path, {"symbol": venue, "limit": int(limit)})
        bids = tuple(dc.OrderBookLevel(
            _atomic(item[0], MICRO, "bid"),
            max(1, _units(item[1], "bidQty"))) for item in raw.get("bids") or ())
        asks = tuple(dc.OrderBookLevel(
            _atomic(item[0], MICRO, "ask"),
            max(1, _units(item[1], "askQty"))) for item in raw.get("asks") or ())
        return dc.OrderBook(
            symbol=full_symbol(self.exchange, venue), bids=bids, asks=asks,
            timestamp=_timestamp(raw.get("E") or raw.get("lastUpdateId") or 0),
            exchange=self.exchange)

    def fetch_candles(self, symbol: str, start: Any, end: Any,
                      resolution: str = "5m") -> Tuple[dc.Candle, ...]:
        venue = venue_symbol(symbol)
        if not SYMBOL_RE.fullmatch(venue):
            raise dc.ReadOnlyViolation("invalid Binance symbol")
        path = "/api/v3/klines" if self.exchange == SPOT else "/fapi/v1/klines"
        cursor = int(start)
        end_ms = int(end) * 1000
        rows: List[Any] = []
        for _ in range(12):  # bounded: at most 12,000 five-minute bars
            raw = self.get_json(path, {
                "symbol": venue, "interval": resolution,
                "startTime": cursor * 1000, "endTime": end_ms, "limit": 1000})
            if not isinstance(raw, list) or not raw:
                break
            rows.extend(raw)
            last_open = int(raw[-1][0])
            if last_open <= cursor * 1000 or len(raw) < 1000:
                break
            cursor = last_open // 1000 + 1
        out = []
        seen = set()
        for row in rows:
            try:
                opened = _timestamp(row[0])
                if opened in seen:
                    continue
                seen.add(opened)
                out.append(dc.Candle(
                    instrument_symbol=full_symbol(self.exchange, venue),
                    candle_open_at=opened,
                    open_micro_usdt=_atomic(row[1], MICRO, "open"),
                    high_micro_usdt=_atomic(row[2], MICRO, "high"),
                    low_micro_usdt=_atomic(row[3], MICRO, "low"),
                    close_micro_usdt=_atomic(row[4], MICRO, "close"),
                    volume_micro_usdt=_atomic(row[5], MICRO, "volume"),
                    exchange=self.exchange))
            except (dc.AdapterError, IndexError, TypeError):
                continue
        return tuple(out)


__all__ = [
    "SPOT_BASE", "FUTURES_BASE", "SPOT", "FUTURES", "EXCHANGES",
    "BinancePublicClient", "full_symbol", "venue_symbol",
]
