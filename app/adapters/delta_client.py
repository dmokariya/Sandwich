"""Strictly public, read-only Delta Exchange India market-data adapter.

This module contains no signing, credential use, order routing, balance
mutation or private endpoint. Every request is constrained to an allowlist of
public routes/channels before any transport is invoked.

Prices are normalized to integer micro-USDT (1 USDT = 1,000,000). A contract
multiplier is kept as an exact ``Decimal`` because it is a base-asset quantity
(for example 0.001 BTC), not money.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import socket
import ssl
import struct
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from app.domain import universe

BASE_URL = "https://api.india.delta.exchange"
WS_URL = "wss://socket.india.delta.exchange"

MICRO_USDT = 1_000_000
PAISE = 100
SATOSHI = 100_000_000
BAR_SECONDS = 300
# Public REST responses are bounded, but Delta's /v2/products grows with the
# options that are currently listed (it crossed 5 MB on 2026-11-24 and blocked
# discovery until the 12:00 UTC expiry shrank it). Keep a generous ceiling so
# a normal listing cycle cannot silently disable a venue.
MAX_BODY_BYTES = 32 * 1024 * 1024
MAX_WS_MESSAGE_BYTES = 1 * 1024 * 1024

PUBLIC_PATHS = frozenset({
    "/v2/products",
    "/v2/tickers",
    "/v2/chart/history",
})
ORDERBOOK_PATH = re.compile(r"^/v2/orderbook/[A-Za-z0-9_-]{1,64}$")
TICKER_PATH = re.compile(r"^/v2/tickers/[A-Za-z0-9_-]{1,64}$")
PUBLIC_WS_CHANNELS = frozenset({"v2/ticker", "l2_updates", "candlestick_5m"})
SYMBOL_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
UNDERLYINGS = universe.UNDERLYINGS
SETTLEMENT_CURRENCIES = frozenset({"USDT", "INR"})


class AdapterError(Exception):
    """Structured adapter failure. Never contains credentials."""

    code = "ADAPTER_ERROR"

    def __init__(self, code: str, detail: str, *, retryable: bool = False) -> None:
        self.code = code
        self.detail = detail
        self.retryable = retryable
        super().__init__("{0}: {1}".format(code, detail))

    def as_dict(self) -> Dict[str, Any]:
        return {
            "ok": False,
            "code": self.code,
            "detail": self.detail,
            "retryable": self.retryable,
        }


class TransportError(AdapterError):
    code = "TRANSPORT_ERROR"


class ResponseError(AdapterError):
    code = "RESPONSE_ERROR"


class NormalizationError(AdapterError):
    code = "NORMALIZATION_ERROR"


class ReadOnlyViolation(AssertionError):
    """Raised before transport when a route/channel is not public read-only."""

    code = "READ_ONLY_VIOLATION"

    def __init__(self, detail: str) -> None:
        self.detail = detail
        super().__init__("{0}: {1}".format(self.code, detail))

    def as_dict(self) -> Dict[str, Any]:
        return {"ok": False, "code": self.code, "detail": self.detail}


@dataclass(frozen=True)
class InstrumentSpec:
    symbol: str
    underlying: str
    instrument_type: str
    settlement_currency: str
    tick_size_micro_usdt: int
    strike_price_micro_usdt: Optional[int]
    lot_size: int
    contract_multiplier: Decimal
    expiry_at: Optional[str]
    quote_currency: str = "USDT"
    exchange: str = "DELTA_INDIA"
    base_currency: str = ""
    min_order_size: Decimal = Decimal(1)
    quantity_precision: int = 0
    trading_status: str = "operational"
    data_quality: str = "VERIFIED"
    initial_margin_e8: int = 0
    maintenance_margin_e8: int = 0
    liquidation_fee_e8: int = 0


@dataclass(frozen=True)
class Ticker:
    symbol: str
    mark_price_micro_usdt: int
    index_price_micro_usdt: int
    best_bid_micro_usdt: Optional[int]
    best_ask_micro_usdt: Optional[int]
    timestamp: str
    delta: Optional[Decimal] = None
    vega_micro_usdt: Optional[int] = None
    iv: Optional[Decimal] = None
    # Liquidity inputs for Constitution Article IV §4.6 (L-2, L-3, L-5, L-6,
    # L-7). Absent values fail the Gate closed; they are never defaulted to a
    # permissive number.
    turnover_24h_micro_usdt: Optional[int] = None
    open_interest_micro_usdt: Optional[int] = None
    bid_size_contracts: Optional[int] = None
    ask_size_contracts: Optional[int] = None
    # Perpetual funding: the venue publishes a percentage per 8-hour cycle.
    # Stored as a fraction in 1e-8 units (0.01% -> 1_000). Spot/options carry 0.
    funding_rate_e8: Optional[int] = None
    exchange: str = "DELTA_INDIA"
    quote_currency: str = "USDT"
    next_funding_at: Optional[str] = None


@dataclass(frozen=True)
class OrderBookLevel:
    price_micro_usdt: int
    size_contracts: int


@dataclass(frozen=True)
class OrderBook:
    symbol: str
    bids: Tuple[OrderBookLevel, ...]
    asks: Tuple[OrderBookLevel, ...]
    timestamp: str
    exchange: str = "DELTA_INDIA"


@dataclass(frozen=True)
class Candle:
    instrument_symbol: str
    candle_open_at: str
    open_micro_usdt: int
    high_micro_usdt: int
    low_micro_usdt: int
    close_micro_usdt: int
    volume_micro_usdt: int
    bar_seconds: int = BAR_SECONDS
    exchange: str = "DELTA_INDIA"


def assert_public_path(path: str) -> str:
    """Return the normalized public path or raise before any transport call."""
    parsed = urllib.parse.urlsplit(path)
    if parsed.scheme or parsed.netloc:
        raise ReadOnlyViolation("absolute URLs are not accepted")
    clean = parsed.path
    if (clean in PUBLIC_PATHS or ORDERBOOK_PATH.fullmatch(clean)
            or TICKER_PATH.fullmatch(clean)):
        return clean
    raise ReadOnlyViolation("route is not in the public read-only allowlist")


def assert_public_channel(channel: str) -> str:
    if channel not in PUBLIC_WS_CHANNELS:
        raise ReadOnlyViolation("channel is not in the public read-only allowlist")
    return channel


def assert_symbol(symbol: str) -> str:
    if not isinstance(symbol, str) or not SYMBOL_PATTERN.fullmatch(symbol):
        raise ReadOnlyViolation("invalid instrument symbol")
    return symbol


def _decimal(value: Any, field: str) -> Decimal:
    if isinstance(value, bool) or isinstance(value, float):
        raise NormalizationError(
            "NORMALIZATION_ERROR", "{0} must be an exact decimal".format(field))
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise NormalizationError(
            "NORMALIZATION_ERROR", "{0} is not numeric".format(field)) from exc


def _atomic(value: Any, scale: int, field: str) -> int:
    decimal = _decimal(value, field)
    if not decimal.is_finite():
        raise NormalizationError(
            "NORMALIZATION_ERROR", "{0} is not finite".format(field))
    quantized = (decimal * scale).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    return int(quantized)


def _size_at_least_one(value: Any, field: str) -> int:
    decimal = _decimal(value, field)
    if not decimal.is_finite() or decimal < 0:
        raise NormalizationError(
            "NORMALIZATION_ERROR", "{0} must be non-negative".format(field))
    return int(decimal.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _integer(value: Any, field: str) -> int:
    decimal = _decimal(value, field)
    if decimal != decimal.to_integral_value():
        raise NormalizationError(
            "NORMALIZATION_ERROR", "{0} must be an integer".format(field))
    return int(decimal)


def _pick(raw: Mapping[str, Any], *keys: str) -> Any:
    for key in keys:
        if key in raw and raw[key] is not None:
            return raw[key]
    return None


def _asset_symbol(value: Any) -> Any:
    if isinstance(value, Mapping):
        return value.get("symbol")
    return value


def _underlying(value: Any) -> str:
    """Map an asset symbol to the frozen register by exact token.

    Prefix matching is forbidden. The venue lists ``ETHFIUSD`` and
    ``ETHBTC``; a prefix rule would file both as ``ETH`` and mis-route a
    perpetual into the ETH basket.
    """
    matched = universe.normalize_underlying(_asset_symbol(value))
    if matched is None:
        raise NormalizationError(
            "NORMALIZATION_ERROR",
            "unsupported underlying {0!r}".format(value))
    return matched


def _instrument_type(value: Any) -> str:
    text = str(value or "").lower()
    if "call" in text:
        return "CALL"
    if "put" in text:
        return "PUT"
    if "spot" in text:
        return "SPOT"
    if "perpetual" in text or "future" in text or "perp" in text:
        return "PERP"
    raise NormalizationError(
        "NORMALIZATION_ERROR", "unsupported instrument type {0!r}".format(value))


def _settlement_currency(value: Any) -> str:
    text = str(_asset_symbol(value) or "").upper()
    if text == "USD":
        # Delta India labels USDT-margined crypto contracts as USD.
        text = "USDT"
    if text in SETTLEMENT_CURRENCIES:
        return text
    raise NormalizationError(
        "NORMALIZATION_ERROR", "unsupported settlement currency {0!r}".format(value))


def _iso_timestamp(value: Any) -> str:
    if value is None:
        return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
    if isinstance(value, float):
        raise NormalizationError(
            "NORMALIZATION_ERROR", "timestamp must be exact")
    if isinstance(value, int):
        if value > 100_000_000_000_000_000:
            seconds = value / 1_000_000_000
        elif value > 100_000_000_000_000:
            seconds = value / 1_000_000
        elif value > 10_000_000_000:
            seconds = value / 1000
        else:
            seconds = value
        stamp = datetime.fromtimestamp(seconds, timezone.utc)
    else:
        text = str(value).strip()
        try:
            if text.endswith("Z"):
                text = text[:-1] + "+00:00"
            stamp = datetime.fromisoformat(text)
            if stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=timezone.utc)
            stamp = stamp.astimezone(timezone.utc)
        except ValueError as exc:
            raise NormalizationError(
                "NORMALIZATION_ERROR", "invalid timestamp") from exc
    return stamp.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _result(payload: Mapping[str, Any]) -> Any:
    if not isinstance(payload, Mapping):
        raise ResponseError("RESPONSE_ERROR", "response root must be an object")
    if payload.get("success") is False:
        raise ResponseError(
            "RESPONSE_ERROR",
            str(payload.get("error") or payload.get("message") or "request failed"))
    if "result" in payload:
        return payload["result"]
    return payload


def _sequence(value: Any, field: str) -> Sequence[Any]:
    if isinstance(value, Mapping):
        return list(value.values())
    if isinstance(value, (list, tuple)):
        return value
    raise ResponseError("RESPONSE_ERROR", "{0} must be a list".format(field))


def normalize_instrument(raw: Mapping[str, Any]) -> InstrumentSpec:
    symbol = str(_pick(raw, "symbol", "instrument_symbol") or "")
    assert_symbol(symbol)
    underlying = _underlying(_pick(
        raw, "underlying_asset_symbol", "underlying_asset", "underlying", "base_asset"))
    instrument_type = _instrument_type(_pick(
        raw, "contract_type", "instrument_type", "type"))
    quoted = _pick(raw, "quoting_asset", "quote_asset", "settling_asset",
                   "settlement_currency")
    settlement = _settlement_currency(_pick(
        raw, "settlement_currency", "settling_asset", "settlement_asset",
        "quote_asset", "quoting_asset"))
    quote_currency = (_settlement_currency(quoted)
                      if quoted is not None else settlement)
    tick = _atomic(_pick(raw, "tick_size", "tick_size_usdt"), MICRO_USDT, "tick_size")
    strike_raw = _pick(raw, "strike_price", "strike")
    strike = _atomic(strike_raw, MICRO_USDT, "strike_price") if strike_raw is not None else None
    lot = _integer(_pick(raw, "lot_size", "lot") or 1, "lot_size")
    multiplier_raw = _pick(raw, "contract_multiplier", "multiplier", "contract_value")
    multiplier = _decimal(multiplier_raw, "contract_multiplier")
    if tick <= 0 or lot <= 0 or multiplier <= 0:
        raise NormalizationError(
            "NORMALIZATION_ERROR", "instrument sizes/multipliers must be positive")
    expiry_raw = _pick(raw, "expiry", "expiry_at", "settlement_time", "expiration")
    expiry = _iso_timestamp(expiry_raw) if expiry_raw is not None else None
    if instrument_type in ("PERP", "SPOT") and (strike is not None or expiry is not None):
        raise NormalizationError(
            "NORMALIZATION_ERROR",
            "perpetual/spot must not carry strike or expiry")
    if instrument_type in ("CALL", "PUT") and (strike is None or expiry is None):
        raise NormalizationError(
            "NORMALIZATION_ERROR", "option requires strike and expiry")
    return InstrumentSpec(
        symbol=symbol,
        underlying=underlying,
        instrument_type=instrument_type,
        settlement_currency=settlement,
        tick_size_micro_usdt=tick,
        strike_price_micro_usdt=strike,
        lot_size=lot,
        contract_multiplier=multiplier,
        expiry_at=expiry,
        quote_currency=quote_currency,
        exchange="DELTA_INDIA",
        base_currency=underlying,
        min_order_size=Decimal(lot),
        quantity_precision=0,
        trading_status=str(raw.get("trading_status") or "operational"),
    )


def normalize_ticker(raw: Mapping[str, Any]) -> Ticker:
    symbol = str(_pick(raw, "symbol", "instrument_symbol") or "")
    assert_symbol(symbol)
    mark = _atomic(_pick(raw, "mark_price", "mark", "close", "ltp"),
                   MICRO_USDT, "mark_price")
    index_raw = _pick(raw, "index_price", "spot_price", "index")
    index = _atomic(index_raw, MICRO_USDT, "index_price") if index_raw is not None else mark
    quotes = raw.get("quotes") if isinstance(raw.get("quotes"), Mapping) else {}
    greeks = raw.get("greeks") if isinstance(raw.get("greeks"), Mapping) else {}
    bid_raw = _pick(raw, "best_bid", "bid") or quotes.get("best_bid")
    ask_raw = _pick(raw, "best_ask", "ask") or quotes.get("best_ask")
    bid = _atomic(bid_raw, MICRO_USDT, "best_bid") if bid_raw is not None else None
    ask = _atomic(ask_raw, MICRO_USDT, "best_ask") if ask_raw is not None else None
    delta_raw = _pick(raw, "delta", "option_delta") or greeks.get("delta")
    vega_raw = _pick(raw, "vega", "option_vega") or greeks.get("vega")
    iv_raw = (_pick(raw, "iv", "implied_volatility")
              or quotes.get("mark_iv") or raw.get("mark_vol")
              or quotes.get("bid_iv") or quotes.get("ask_iv"))
    turnover_raw = _pick(raw, "turnover_usd", "turnover_24h_usd")
    oi_raw = _pick(raw, "oi_value_usd", "open_interest_usd")
    bid_size_raw = quotes.get("bid_size")
    ask_size_raw = quotes.get("ask_size")
    funding_raw = _pick(raw, "funding_rate", "funding")
    return Ticker(
        symbol=symbol,
        mark_price_micro_usdt=mark,
        index_price_micro_usdt=index,
        best_bid_micro_usdt=bid,
        best_ask_micro_usdt=ask,
        timestamp=_iso_timestamp(_pick(raw, "timestamp", "ts", "time")),
        delta=_decimal(delta_raw, "delta") if delta_raw is not None else None,
        vega_micro_usdt=(
            _atomic(vega_raw, MICRO_USDT, "vega")
            if vega_raw is not None else None),
        iv=_decimal(iv_raw, "iv") if iv_raw is not None else None,
        turnover_24h_micro_usdt=(
            _atomic(turnover_raw, MICRO_USDT, "turnover_usd")
            if turnover_raw is not None else None),
        open_interest_micro_usdt=(
            _atomic(oi_raw, MICRO_USDT, "oi_value_usd")
            if oi_raw is not None else None),
        bid_size_contracts=(
            _size_at_least_one(bid_size_raw, "bid_size")
            if bid_size_raw is not None else None),
        ask_size_contracts=(
            _size_at_least_one(ask_size_raw, "ask_size")
            if ask_size_raw is not None else None),
        funding_rate_e8=(
            _atomic(funding_raw, 1_000_000, "funding_rate")
            if funding_raw is not None else None),
        exchange="DELTA_INDIA",
        quote_currency=("INR" if symbol.upper().endswith("_INR") else "USDT"),
    )


def _level(raw: Any) -> OrderBookLevel:
    if isinstance(raw, Mapping):
        price_raw = _pick(raw, "price")
        size_raw = _pick(raw, "size", "quantity")
    elif isinstance(raw, (list, tuple)) and len(raw) >= 2:
        price_raw, size_raw = raw[0], raw[1]
    else:
        raise ResponseError("RESPONSE_ERROR", "invalid order-book level")
    return OrderBookLevel(
        price_micro_usdt=_atomic(price_raw, MICRO_USDT, "book price"),
        size_contracts=_size_at_least_one(size_raw, "book size"),
    )


def normalize_orderbook(raw: Mapping[str, Any]) -> OrderBook:
    symbol = str(_pick(raw, "symbol", "instrument_symbol") or "")
    assert_symbol(symbol)
    bids = tuple(sorted(
        (level for level in (_level(item) for item in _sequence(
            _pick(raw, "bids") or [], "bids")) if level.size_contracts > 0),
        key=lambda level: level.price_micro_usdt, reverse=True))
    asks = tuple(sorted(
        (level for level in (_level(item) for item in _sequence(
            _pick(raw, "asks") or [], "asks")) if level.size_contracts > 0),
        key=lambda level: level.price_micro_usdt))
    return OrderBook(
        symbol=symbol,
        bids=bids,
        asks=asks,
        timestamp=_iso_timestamp(_pick(raw, "timestamp", "ts", "time")),
        exchange="DELTA_INDIA",
    )


def normalize_candle(raw: Mapping[str, Any]) -> Candle:
    symbol = str(_pick(raw, "symbol", "instrument_symbol") or "")
    assert_symbol(symbol)
    stamp = _pick(raw, "candle_start_time", "open_time", "candle_open_at",
                  "time", "timestamp")
    candle = Candle(
        instrument_symbol=symbol,
        candle_open_at=_iso_timestamp(stamp),
        open_micro_usdt=_atomic(_pick(raw, "open"), MICRO_USDT, "open"),
        high_micro_usdt=_atomic(_pick(raw, "high"), MICRO_USDT, "high"),
        low_micro_usdt=_atomic(_pick(raw, "low"), MICRO_USDT, "low"),
        close_micro_usdt=_atomic(_pick(raw, "close"), MICRO_USDT, "close"),
        volume_micro_usdt=_atomic(_pick(raw, "volume") or 0, MICRO_USDT, "volume"),
        exchange="DELTA_INDIA",
    )
    if candle.high_micro_usdt < max(candle.open_micro_usdt, candle.close_micro_usdt):
        raise NormalizationError("NORMALIZATION_ERROR", "high below open/close")
    if candle.low_micro_usdt > min(candle.open_micro_usdt, candle.close_micro_usdt):
        raise NormalizationError("NORMALIZATION_ERROR", "low above open/close")
    return candle


def _is_closed(candle: Candle) -> bool:
    """True when the bar's open time plus its duration is in the past."""
    try:
        text = candle.candle_open_at.replace("Z", "+00:00")
        opened = datetime.fromisoformat(text)
        if opened.tzinfo is None:
            opened = opened.replace(tzinfo=timezone.utc)
        now = datetime.now(timezone.utc)
        return opened.timestamp() + candle.bar_seconds <= now.timestamp()
    except (TypeError, ValueError):
        return False


def _loads(text: Any) -> Any:
    if isinstance(text, Mapping):
        return text
    if isinstance(text, bytes):
        try:
            text = text.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ResponseError("RESPONSE_ERROR", "response is not UTF-8") from exc
    if not isinstance(text, str):
        raise ResponseError("RESPONSE_ERROR", "response must be text or JSON object")
    try:
        return json.loads(text, parse_float=Decimal)
    except (json.JSONDecodeError, ValueError) as exc:
        raise ResponseError("RESPONSE_ERROR", "response is not valid JSON") from exc


def _urllib_get(url: str, timeout: float) -> str:
    request = urllib.request.Request(
        url, method="GET",
        headers={"Accept": "application/json", "User-Agent": "Sandwich/0.1"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read(MAX_BODY_BYTES + 1)
    except urllib.error.HTTPError as exc:
        raise TransportError(
            "TRANSPORT_ERROR", "HTTP {0}".format(exc.code), retryable=False) from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise TransportError(
            "TRANSPORT_ERROR", "network request failed", retryable=False) from exc
    if len(body) > MAX_BODY_BYTES:
        raise TransportError("TRANSPORT_ERROR", "response exceeds size limit")
    try:
        return body.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ResponseError("RESPONSE_ERROR", "response is not UTF-8") from exc


class DeltaPublicClient:
    """Read-only REST client. Only public routes can reach the transport."""

    def __init__(self, transport: Optional[Callable[[str], Any]] = None,
                 timeout: float = 5.0) -> None:
        self._transport = transport
        self._timeout = timeout

    def get_json(self, path: str, params: Optional[Mapping[str, Any]] = None) -> Any:
        clean = assert_public_path(path)
        url = BASE_URL + clean
        if params:
            query = urllib.parse.urlencode(
                {key: value for key, value in params.items() if value is not None})
            if query:
                url = url + "?" + query
        if self._transport is None:
            text = _urllib_get(url, self._timeout)
        else:
            try:
                text = self._transport(url)
            except AdapterError:
                raise
            except Exception as exc:
                raise TransportError(
                    "TRANSPORT_ERROR", "fixture transport failed") from exc
        return _loads(text)

    def fetch_products(self) -> Tuple[InstrumentSpec, ...]:
        products = []
        for item in _sequence(
                _result(self.get_json("/v2/products")), "products"):
            if not isinstance(item, Mapping):
                continue
            if item.get("state") not in (None, "live"):
                continue
            if item.get("trading_status") not in (None, "operational"):
                continue
            try:
                products.append(normalize_instrument(item))
            except NormalizationError:
                continue
        return tuple(products)

    def fetch_tickers(self) -> Tuple[Ticker, ...]:
        tickers = []
        for item in _sequence(
                _result(self.get_json("/v2/tickers")), "tickers"):
            if not isinstance(item, Mapping):
                continue
            try:
                tickers.append(normalize_ticker(item))
            except (NormalizationError, ValueError):
                continue
        return tuple(tickers)

    def fetch_orderbook(self, symbol: str) -> OrderBook:
        assert_symbol(symbol)
        return normalize_orderbook(
            _result(self.get_json("/v2/orderbook/{0}".format(symbol))))

    def fetch_ticker(self, symbol: str) -> Ticker:
        """One public ticker. Narrow, fast and read-only."""
        assert_symbol(symbol)
        payload = _result(self.get_json("/v2/tickers/{0}".format(symbol)))
        if isinstance(payload, (list, tuple)):
            if not payload:
                raise ResponseError("RESPONSE_ERROR", "empty ticker result")
            payload = payload[0]
        if not isinstance(payload, Mapping):
            # Delta returns {"success": true, "result": null} once an
            # instrument expires. Fail cleanly instead of tripping inside
            # normalize_ticker while the exit review is closing the position.
            raise ResponseError(
                "RESPONSE_ERROR",
                "ticker result missing for {0}".format(symbol))
        return normalize_ticker(payload)

    def fetch_candles(self, symbol: str, start: Any, end: Any,
                      resolution: str = "5m") -> Tuple[Candle, ...]:
        assert_symbol(symbol)
        resolution = {"5m": "5", "15m": "15", "1h": "60",
                      "4h": "240", "1d": "D"}.get(resolution, resolution)
        payload = _result(self.get_json(
            "/v2/chart/history",
            {"symbol": symbol, "resolution": resolution,
             "from": start, "to": end}))
        if isinstance(payload, Mapping) and "t" in payload:
            rows = []
            for index, stamp in enumerate(payload.get("t") or ()):
                rows.append({
                    "symbol": symbol, "time": stamp,
                    "open": (payload.get("o") or [None])[index],
                    "high": (payload.get("h") or [None])[index],
                    "low": (payload.get("l") or [None])[index],
                    "close": (payload.get("c") or [None])[index],
                    "volume": (payload.get("v") or [0])[index],
                })
            candles = [normalize_candle(row) for row in rows]
        else:
            candles = [
                normalize_candle(item) for item in _sequence(payload, "candles")
                if isinstance(item, Mapping)]
        # Never expose a forming bar to the evaluator. REST history includes
        # the current bucket; only a bar whose close time has passed is closed.
        return tuple(candle for candle in candles if _is_closed(candle))


def build_subscription(
        channels: Iterable[str], symbols: Iterable[str],
        channel_symbols: Optional[Mapping[str, Iterable[str]]] = None) -> str:
    """Build one public subscribe frame.

    ``channel_symbols`` lets a channel carry a narrower symbol set than the
    union of all subscriptions. Ticker and candle channels can stay broad while
    the high-volume L2 channel is limited to execution-critical symbols.
    """
    channel_list = []
    for channel in channels:
        assert_public_channel(channel)
        channel_list.append(str(channel))
    symbol_list = [assert_symbol(symbol) for symbol in symbols]
    if not channel_list or not symbol_list:
        raise ReadOnlyViolation("subscription needs public channels and symbols")
    payload = []
    for channel in channel_list:
        scoped = symbol_list
        if channel_symbols is not None and channel in channel_symbols:
            scoped = [assert_symbol(symbol)
                      for symbol in channel_symbols[channel]]
            if not scoped:
                raise ReadOnlyViolation(
                    "channel {0} has no scoped symbols".format(channel))
        if not scoped:
            continue
        payload.append({"name": channel, "symbols": scoped})
    if not payload:
        raise ReadOnlyViolation("subscription has no scoped symbols")
    return json.dumps({
        "type": "subscribe",
        "payload": {"channels": payload},
    }, separators=(",", ":"))


def encode_frame(opcode: int, payload: bytes, mask: bool = True) -> bytes:
    first = 0x80 | (opcode & 0x0F)
    length = len(payload)
    if length < 126:
        header = bytearray([first, length | (0x80 if mask else 0)])
    elif length < 65536:
        header = bytearray([first, 126 | (0x80 if mask else 0)])
        header.extend(struct.pack("!H", length))
    else:
        header = bytearray([first, 127 | (0x80 if mask else 0)])
        header.extend(struct.pack("!Q", length))
    if not mask:
        return bytes(header) + payload
    key = os.urandom(4)
    masked = bytes(value ^ key[index % 4] for index, value in enumerate(payload))
    return bytes(header) + key + masked


def decode_frame(data: bytes) -> Tuple[bool, int, bytes]:
    if len(data) < 2:
        raise ResponseError("RESPONSE_ERROR", "short WebSocket frame")
    first, second = data[0], data[1]
    fin = bool(first & 0x80)
    opcode = first & 0x0F
    masked = bool(second & 0x80)
    length = second & 0x7F
    offset = 2
    if length == 126:
        if len(data) < offset + 2:
            raise ResponseError("RESPONSE_ERROR", "short WebSocket length")
        length = struct.unpack("!H", data[offset:offset + 2])[0]
        offset += 2
    elif length == 127:
        if len(data) < offset + 8:
            raise ResponseError("RESPONSE_ERROR", "short WebSocket length")
        length = struct.unpack("!Q", data[offset:offset + 8])[0]
        offset += 8
    key = b""
    if masked:
        if len(data) < offset + 4:
            raise ResponseError("RESPONSE_ERROR", "short WebSocket mask")
        key = data[offset:offset + 4]
        offset += 4
    if len(data) < offset + length:
        raise ResponseError("RESPONSE_ERROR", "short WebSocket payload")
    payload = data[offset:offset + length]
    if masked:
        payload = bytes(value ^ key[index % 4]
                        for index, value in enumerate(payload))
    return fin, opcode, payload


class StdlibWebSocket:
    """Minimal public WebSocket client. No private auth, no retry loop."""

    def __init__(self, sock: socket.socket, buffer: bytes = b"") -> None:
        self._sock = sock
        self._buffer = buffer
        self._open = True

    @classmethod
    def connect(cls, url: str = WS_URL, timeout: float = 10.0) -> "StdlibWebSocket":
        parsed = urllib.parse.urlsplit(url)
        if parsed.scheme != "wss" or parsed.hostname != "socket.india.delta.exchange":
            raise ReadOnlyViolation("WebSocket URL must be the public endpoint")
        context = ssl.create_default_context()
        raw = socket.create_connection(
            (parsed.hostname, parsed.port or 443), timeout=timeout)
        sock = context.wrap_socket(raw, server_hostname=parsed.hostname)
        sock.settimeout(timeout)
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        path = parsed.path or "/"
        request = (
            "GET {0} HTTP/1.1\r\n"
            "Host: {1}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            "Sec-WebSocket-Key: {2}\r\n"
            "Sec-WebSocket-Version: 13\r\n"
            "\r\n".format(path, parsed.hostname, key))
        try:
            sock.sendall(request.encode("ascii"))
            response = b""
            while b"\r\n\r\n" not in response:
                chunk = sock.recv(4096)
                if not chunk:
                    raise TransportError("TRANSPORT_ERROR", "WebSocket handshake closed")
                response += chunk
                if len(response) > 16 * 1024:
                    raise TransportError("TRANSPORT_ERROR", "WebSocket header too large")
        except (OSError, TransportError):
            sock.close()
            raise
        header, remainder = response.split(b"\r\n\r\n", 1)
        lines = header.decode("latin-1").split("\r\n")
        if not lines or "101" not in lines[0]:
            sock.close()
            raise TransportError("TRANSPORT_ERROR", "WebSocket upgrade refused")
        expected = base64.b64encode(hashlib.sha1(
            (key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode("ascii")
        ).digest()).decode("ascii")
        if not any(line.lower().startswith("sec-websocket-accept:")
                   and line.split(":", 1)[1].strip() == expected
                   for line in lines[1:]):
            sock.close()
            raise TransportError("TRANSPORT_ERROR", "WebSocket accept mismatch")
        return cls(sock, remainder)

    def _recv_exact(self, length: int) -> bytes:
        data = self._buffer
        while len(data) < length:
            chunk = self._sock.recv(4096)
            if not chunk:
                self._open = False
                raise TransportError("TRANSPORT_ERROR", "WebSocket closed")
            data += chunk
        self._buffer = data[length:]
        return data[:length]

    def _read_frame(self) -> Tuple[bool, int, bytes]:
        first, second = self._recv_exact(2)
        fin = bool(first & 0x80)
        opcode = first & 0x0F
        masked = bool(second & 0x80)
        length = second & 0x7F
        if length == 126:
            length = struct.unpack("!H", self._recv_exact(2))[0]
        elif length == 127:
            length = struct.unpack("!Q", self._recv_exact(8))[0]
        if length > MAX_WS_MESSAGE_BYTES:
            raise TransportError("TRANSPORT_ERROR", "WebSocket frame too large")
        key = self._recv_exact(4) if masked else b""
        payload = self._recv_exact(length)
        if masked:
            payload = bytes(value ^ key[index % 4]
                            for index, value in enumerate(payload))
        return fin, opcode, payload

    def _send_frame(self, opcode: int, payload: bytes) -> None:
        self._sock.sendall(encode_frame(opcode, payload, mask=True))

    def send_text(self, text: str) -> None:
        self._send_frame(0x1, text.encode("utf-8"))

    def recv_text(self) -> str:
        parts: List[bytes] = []
        while self._open:
            fin, opcode, payload = self._read_frame()
            if opcode == 0x9:
                self._send_frame(0xA, payload)
                continue
            if opcode == 0xA:
                continue
            if opcode == 0x8:
                self.close()
                raise TransportError("TRANSPORT_ERROR", "WebSocket closed by peer")
            if opcode in (0x1, 0x2):
                parts = [payload]
            elif opcode == 0x0:
                parts.append(payload)
            else:
                continue
            if fin:
                return b"".join(parts).decode("utf-8", errors="replace")
        raise TransportError("TRANSPORT_ERROR", "WebSocket is closed")

    def close(self) -> None:
        if not self._open:
            return
        self._open = False
        try:
            self._send_frame(0x8, b"")
        except OSError:
            pass
        try:
            self._sock.close()
        except OSError:
            pass


class DeltaWebSocketFeed:
    """Public-channel feed. No retries, no private channels, no threads."""

    def __init__(self, channels: Iterable[str], symbols: Iterable[str],
                 connection: Any = None,
                 connector: Optional[Callable[..., Any]] = None,
                 on_event: Optional[Callable[[Any], None]] = None,
                 channel_symbols: Optional[
                     Mapping[str, Iterable[str]]] = None) -> None:
        self.channels = tuple(assert_public_channel(channel)
                              for channel in channels)
        self.symbols = tuple(assert_symbol(symbol) for symbol in symbols)
        self.channel_symbols = {
            str(channel): tuple(assert_symbol(symbol) for symbol in scoped)
            for channel, scoped in (channel_symbols or {}).items()}
        if not self.channels or not self.symbols:
            raise ReadOnlyViolation("feed needs public channels and symbols")
        self._connection = connection
        self._connector = connector or StdlibWebSocket.connect
        self._on_event = on_event
        self._running = False
        # Candlestick updates arrive continuously. Hold the forming bar and
        # emit it only when the next bar starts, so downstream evaluation sees
        # closed five-minute bars only.
        self._pending_candles: Dict[str, Candle] = {}

    def subscription(self) -> str:
        return build_subscription(
            self.channels, self.symbols, self.channel_symbols or None)

    def connect(self) -> Any:
        if self._connection is None:
            self._connection = self._connector(WS_URL)
        return self._connection

    def handle_message(self, message: Any) -> Optional[Any]:
        payload = _loads(message)
        if not isinstance(payload, Mapping):
            raise ResponseError("RESPONSE_ERROR", "WebSocket message is not an object")
        channel = str(_pick(payload, "type", "channel", "name") or "")
        data = _pick(payload, "data", "payload", "result") or payload
        if channel in ("v2/ticker", "ticker"):
            return normalize_ticker(data)
        if channel in ("l2_updates", "l2_orderbook", "orderbook"):
            return normalize_orderbook(data)
        if channel in ("candlestick_5m", "candlestick", "candle"):
            return self._closed_candle(normalize_candle(data))
        return None

    def _closed_candle(self, candle: Candle) -> Optional[Candle]:
        """Buffer the forming bar and return a closed bar when available."""
        symbol = candle.instrument_symbol
        previous = self._pending_candles.get(symbol)
        if previous is None:
            if _is_closed(candle):
                return candle
            self._pending_candles[symbol] = candle
            return None
        if candle.candle_open_at > previous.candle_open_at:
            self._pending_candles[symbol] = candle
            return previous
        if candle.candle_open_at == previous.candle_open_at:
            # Keep the latest update for the currently forming bar.
            self._pending_candles[symbol] = candle
        return None

    def run(self, max_messages: Optional[int] = None) -> int:
        connection = self.connect()
        self._running = True
        delivered = 0
        try:
            connection.send_text(self.subscription())
            while self._running:
                event = self.handle_message(connection.recv_text())
                if event is None:
                    continue
                delivered += 1
                if self._on_event is not None:
                    self._on_event(event)
                if max_messages is not None and delivered >= max_messages:
                    break
        except AdapterError:
            raise
        except Exception as exc:
            raise TransportError(
                "TRANSPORT_ERROR", "WebSocket stream failed", retryable=False) from exc
        finally:
            self._running = False
            try:
                connection.close()
            except Exception:
                pass
        return delivered

    def stop(self) -> None:
        self._running = False

    def close(self) -> None:
        """Stop the loop and close the socket so a blocked recv returns."""
        self._running = False
        self._pending_candles.clear()
        connection, self._connection = self._connection, None
        if connection is not None:
            try:
                connection.close()
            except Exception:
                pass


__all__ = [
    "BASE_URL", "WS_URL", "MICRO_USDT", "PAISE", "SATOSHI",
    "AdapterError", "TransportError", "ResponseError", "NormalizationError",
    "ReadOnlyViolation", "InstrumentSpec", "Ticker", "OrderBookLevel",
    "OrderBook", "Candle", "DeltaPublicClient", "DeltaWebSocketFeed",
    "StdlibWebSocket", "assert_public_path", "assert_public_channel",
    "assert_symbol", "normalize_instrument", "normalize_ticker",
    "normalize_orderbook", "normalize_candle", "build_subscription",
    "encode_frame", "decode_frame",
]
