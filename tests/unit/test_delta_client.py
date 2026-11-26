"""Unit tests for the public read-only Delta adapter."""
from __future__ import annotations

import json
import threading
import unittest
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from app.adapters import delta_client as dc


PRIVATE_PATH = "/" + "v2/" + "or" + "ders"
PRIVATE_CHANNEL = "v2/" + "or" + "ders"


def product_payload() -> dict:
    return {
        "success": True,
        "result": [{
            "symbol": "C-BTC-90000-261120",
            "underlying_asset_symbol": "BTC",
            "contract_type": "call_options",
            "settlement_currency": "USDT",
            "tick_size": "0.5",
            "strike_price": "90000",
            "lot_size": "1",
            "contract_multiplier": "0.001",
            "expiry": "2026-11-26T08:00:00Z",
        }],
    }


def ticker_payload() -> dict:
    return {
        "success": True,
        "result": [{
            "symbol": "BTCUSD",
            "mark_price": "90000.5",
            "index_price": "90000",
            "best_bid": "89999.5",
            "best_ask": "90001",
            "timestamp": 1763568000,
        }],
    }


def book_payload() -> dict:
    return {
        "success": True,
        "result": {
            "symbol": "BTCUSD",
            "bids": [["89999", "3"], {"price": "89998", "size": "4"}],
            "asks": [["90001", "2"], ["90002", "5"]],
            "timestamp": 1763568000,
        },
    }


def candle_payload() -> dict:
    return {
        "success": True,
        "result": [{
            "symbol": "BTCUSD",
            "time": 1763568000,
            "open": "90000",
            "high": "90100",
            "low": "89900",
            "close": "90050",
            "volume": "123.5",
        }],
    }


class FakeTransport:
    def __init__(self, payloads=None, error=None):
        self.payloads = payloads or {}
        self.error = error
        self.calls = []

    def __call__(self, url):
        self.calls.append(url)
        if self.error is not None:
            raise self.error
        path = url.split("?", 1)[0].replace(dc.BASE_URL, "")
        return json.dumps(self.payloads[path])


class GuardTests(unittest.TestCase):
    def test_public_rest_paths_are_allowed(self):
        for path in ("/v2/products", "/v2/tickers", "/v2/chart/history",
                     "/v2/orderbook/BTCUSD", "/v2/tickers/BTCUSD"):
            self.assertEqual(dc.assert_public_path(path), path)

    def test_private_rest_path_is_rejected_before_transport(self):
        transport = FakeTransport()
        client = dc.DeltaPublicClient(transport=transport)
        with self.assertRaises(dc.ReadOnlyViolation):
            client.get_json(PRIVATE_PATH)
        self.assertEqual(transport.calls, [])

    def test_absolute_url_is_rejected(self):
        with self.assertRaises(dc.ReadOnlyViolation):
            dc.assert_public_path(dc.BASE_URL + "/v2/products")

    def test_private_websocket_channel_is_rejected(self):
        with self.assertRaises(dc.ReadOnlyViolation):
            dc.build_subscription([PRIVATE_CHANNEL], ["BTCUSD"])

    def test_public_websocket_channels_are_allowed(self):
        payload = json.loads(dc.build_subscription(
            ["v2/ticker", "l2_updates", "candlestick_5m"], ["BTCUSD"]))
        self.assertEqual(payload["type"], "subscribe")


    def test_channel_scoped_subscription_keeps_l2_narrow(self):
        payload = json.loads(dc.build_subscription(
            ["v2/ticker", "l2_updates", "candlestick_5m"],
            ["BTCUSD", "AVAXUSD", "C-BTC-100000"],
            {"l2_updates": ["BTCUSD", "C-BTC-100000"],
             "candlestick_5m": ["BTCUSD", "AVAXUSD"]}))
        channels = {item["name"]: item["symbols"]
                    for item in payload["payload"]["channels"]}
        self.assertEqual(channels["v2/ticker"],
                         ["BTCUSD", "AVAXUSD", "C-BTC-100000"])
        self.assertEqual(channels["l2_updates"],
                         ["BTCUSD", "C-BTC-100000"])
        self.assertEqual(channels["candlestick_5m"],
                         ["BTCUSD", "AVAXUSD"])

    def test_empty_channel_scope_is_rejected(self):
        with self.assertRaises(dc.ReadOnlyViolation):
            dc.build_subscription(
                ["v2/ticker", "l2_updates"], ["BTCUSD"],
                {"l2_updates": []})


class NormalizationTests(unittest.TestCase):
    def test_instrument_uses_micro_usdt_integers(self):
        spec = dc.normalize_instrument(product_payload()["result"][0])
        self.assertEqual(spec.tick_size_micro_usdt, 500_000)
        self.assertEqual(spec.strike_price_micro_usdt, 90_000_000_000)
        self.assertEqual(spec.contract_multiplier, Decimal("0.001"))
        self.assertEqual(spec.instrument_type, "CALL")
        self.assertEqual(spec.underlying, "BTC")

    def test_perpetual_has_no_strike_or_expiry(self):
        raw = product_payload()["result"][0].copy()
        raw.update({"symbol": "BTCUSD", "contract_type": "perpetual_futures",
                    "strike_price": None, "expiry": None})
        spec = dc.normalize_instrument(raw)
        self.assertEqual(spec.instrument_type, "PERP")
        self.assertIsNone(spec.strike_price_micro_usdt)
        self.assertIsNone(spec.expiry_at)

    def test_option_requires_strike_and_expiry(self):
        raw = product_payload()["result"][0].copy()
        raw["strike_price"] = None
        with self.assertRaises(dc.NormalizationError):
            dc.normalize_instrument(raw)

    def test_ticker_normalizes_to_micro_usdt(self):
        ticker = dc.normalize_ticker(ticker_payload()["result"][0])
        self.assertEqual(ticker.mark_price_micro_usdt, 90_000_500_000)
        self.assertEqual(ticker.index_price_micro_usdt, 90_000_000_000)
        self.assertEqual(ticker.best_bid_micro_usdt, 89_999_500_000)
        self.assertEqual(ticker.best_ask_micro_usdt, 90_001_000_000)

    def test_orderbook_sorts_levels(self):
        book = dc.normalize_orderbook(book_payload()["result"])
        self.assertEqual(book.bids[0].price_micro_usdt, 89_999_000_000)
        self.assertEqual(book.asks[0].price_micro_usdt, 90_001_000_000)
        self.assertEqual(book.bids[1].size_contracts, 4)

    def test_candle_normalizes_and_validates_ohlc(self):
        candle = dc.normalize_candle(candle_payload()["result"][0])
        self.assertEqual(candle.open_micro_usdt, 90_000_000_000)
        self.assertEqual(candle.volume_micro_usdt, 123_500_000)
        self.assertEqual(candle.bar_seconds, 300)

    def test_candle_uses_bar_open_not_event_time(self):
        raw = candle_payload()["result"][0].copy()
        raw["timestamp"] = 1_763_568_300_000_000
        raw["candle_start_time"] = 1_763_568_000_000_000
        candle = dc.normalize_candle(raw)
        self.assertEqual(candle.candle_open_at, "2025-11-19T16:00:00.000Z")

    def test_feed_buffers_forming_bar_and_emits_closed_bar(self):
        import time
        now = int(time.time())
        start = now - (now % 300)
        base = {
            "symbol": "BTCUSD",
            "open": "90000", "high": "90100", "low": "89900",
            "close": "90050", "volume": "123.5",
        }
        forming = dict(base, candle_start_time=start * 1_000_000)
        update = dict(base, close="90060",
                      candle_start_time=start * 1_000_000)
        following = dict(base, candle_start_time=(start + 300) * 1_000_000)
        feed = dc.DeltaWebSocketFeed(
            ["candlestick_5m"], ["BTCUSD"])
        self.assertIsNone(feed.handle_message(
            json.dumps({"type": "candlestick_5m", "data": forming})))
        self.assertIsNone(feed.handle_message(
            json.dumps({"type": "candlestick_5m", "data": update})))
        closed = feed.handle_message(
            json.dumps({"type": "candlestick_5m", "data": following}))
        self.assertIsInstance(closed, dc.Candle)
        self.assertEqual(closed.close_micro_usdt, 90_060_000_000)
        self.assertEqual(
            closed.candle_open_at,
            dc._iso_timestamp(start))

    def test_float_currency_is_rejected(self):
        raw = ticker_payload()["result"][0].copy()
        raw["mark_price"] = 90000.5
        with self.assertRaises(dc.NormalizationError):
            dc.normalize_ticker(raw)


class ClientTests(unittest.TestCase):
    def test_products_tickers_book_candles_from_fixtures(self):
        transport = FakeTransport({
            "/v2/products": product_payload(),
            "/v2/tickers": ticker_payload(),
            "/v2/orderbook/BTCUSD": book_payload(),
            "/v2/tickers/BTCUSD": ticker_payload(),
            "/v2/chart/history": candle_payload(),
        })
        client = dc.DeltaPublicClient(transport=transport)
        self.assertEqual(len(client.fetch_products()), 1)
        self.assertEqual(len(client.fetch_tickers()), 1)
        self.assertEqual(client.fetch_orderbook("BTCUSD").symbol, "BTCUSD")
        self.assertEqual(client.fetch_ticker("BTCUSD").symbol, "BTCUSD")
        self.assertEqual(len(client.fetch_candles("BTCUSD", 1, 2)), 1)
        self.assertTrue(all(call.startswith(dc.BASE_URL) for call in transport.calls))

    def test_transport_failure_is_structured_and_not_retried(self):
        transport = FakeTransport(error=OSError("simulated outage"))
        client = dc.DeltaPublicClient(transport=transport)
        with self.assertRaises(dc.TransportError) as caught:
            client.fetch_tickers()
        self.assertEqual(len(transport.calls), 1)
        self.assertFalse(caught.exception.retryable)
        self.assertEqual(caught.exception.code, "TRANSPORT_ERROR")

    def test_bad_json_is_a_structured_response_error(self):
        client = dc.DeltaPublicClient(transport=lambda url: "not-json")
        with self.assertRaises(dc.ResponseError):
            client.fetch_tickers()

    def test_expired_instrument_null_ticker_is_a_clean_response_error(self):
        # Delta answers {"success": true, "result": null} once a contract has
        # expired. The exit review must skip it, not trip on a None payload.
        transport = FakeTransport({
            "/v2/tickers/C-BTC-63400-261126": {
                "success": True, "result": None},
        })
        client = dc.DeltaPublicClient(transport=transport)
        with self.assertRaises(dc.ResponseError) as caught:
            client.fetch_ticker("C-BTC-63400-261126")
        self.assertIn("missing", str(caught.exception))


class FakeConnection:
    def __init__(self, messages, fail=False):
        self.messages = list(messages)
        self.fail = fail
        self.sent = []
        self.closed = False

    def send_text(self, text):
        self.sent.append(text)

    def recv_text(self):
        if self.fail:
            raise OSError("simulated disconnect")
        if not self.messages:
            raise dc.TransportError("TRANSPORT_ERROR", "fixture exhausted")
        return self.messages.pop(0)

    def close(self):
        self.closed = True


class WebSocketFeedTests(unittest.TestCase):
    def test_feed_delivers_three_public_event_types(self):
        connection = FakeConnection([
            json.dumps({"type": "v2/ticker", "data": ticker_payload()["result"][0]}),
            json.dumps({"type": "l2_updates", "data": book_payload()["result"]}),
            json.dumps({"type": "candlestick_5m",
                        "data": candle_payload()["result"][0]}),
        ])
        events = []
        feed = dc.DeltaWebSocketFeed(
            ["v2/ticker", "l2_updates", "candlestick_5m"], ["BTCUSD"],
            connection=connection, on_event=events.append)
        self.assertEqual(feed.run(max_messages=3), 3)
        self.assertIsInstance(events[0], dc.Ticker)
        self.assertIsInstance(events[1], dc.OrderBook)
        self.assertIsInstance(events[2], dc.Candle)
        self.assertTrue(connection.sent)
        self.assertTrue(connection.closed)

    def test_feed_failure_is_fail_closed_without_retry(self):
        connection = FakeConnection([], fail=True)
        feed = dc.DeltaWebSocketFeed(
            ["v2/ticker"], ["BTCUSD"], connection=connection)
        with self.assertRaises(dc.TransportError):
            feed.run(max_messages=1)
        self.assertTrue(connection.closed)

    def test_frame_codec_round_trip(self):
        raw = dc.encode_frame(0x1, b'{"type":"v2/ticker"}', mask=True)
        fin, opcode, payload = dc.decode_frame(raw)
        self.assertTrue(fin)
        self.assertEqual(opcode, 0x1)
        self.assertEqual(payload, b'{"type":"v2/ticker"}')


class BodyLimitTests(unittest.TestCase):
    def test_public_payload_above_five_megabytes_is_accepted(self):
        # Delta /v2/products crossed the old 5 MB ceiling on 2026-11-24 and
        # discovery failed until the 12:00 UTC option expiry shrank it.
        body = ('{"result":"' + "x" * (6 * 1024 * 1024) + '"}').encode("utf-8")

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, fmt, *args):
                return

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            text = dc._urllib_get(
                "http://127.0.0.1:{0}/products".format(
                    server.server_address[1]), 10.0)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(5)
        self.assertGreater(len(text), 5 * 1024 * 1024)


if __name__ == "__main__":
    unittest.main()
