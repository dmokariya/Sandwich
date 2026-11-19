"""Synthetic fixture integration test for the public Delta adapter."""
from __future__ import annotations

import json
import unittest
from decimal import Decimal

from app.adapters import delta_client as dc


def payload_product(symbol, underlying, contract_type, strike, expiry, multiplier):
    return {
        "symbol": symbol,
        "underlying_asset_symbol": underlying,
        "contract_type": contract_type,
        "settlement_currency": "USDT",
        "tick_size": "0.5",
        "strike_price": strike,
        "lot_size": "1",
        "contract_multiplier": multiplier,
        "expiry": expiry,
    }


PRODUCTS = {
    "success": True,
    "result": [
        payload_product("C-BTC-90000-261120", "BTC", "call_options",
                        "90000", "2026-11-26T08:00:00Z", "0.001"),
        payload_product("P-ETH-3200-261120", "ETH", "put_options",
                        "3200", "2026-11-26T08:00:00Z", "0.01"),
    ],
}

TICKERS = {
    "success": True,
    "result": {
        "BTCUSD": {"symbol": "BTCUSD", "mark_price": "90000.5",
                   "index_price": "90000", "best_bid": "89999",
                   "best_ask": "90001", "timestamp": 1763568000},
        "ETHUSD": {"symbol": "ETHUSD", "mark_price": "3200.5",
                   "index_price": "3200", "best_bid": "3199.5",
                   "best_ask": "3201", "timestamp": 1763568000},
    },
}

BOOK = {
    "success": True,
    "result": {
        "symbol": "BTCUSD",
        "bids": [["89999", "3"], ["89998", "2"]],
        "asks": [["90001", "4"], ["90002", "1"]],
        "timestamp": 1763568000,
    },
}

CANDLES = {
    "success": True,
    "result": [
        {"symbol": "BTCUSD", "time": 1763567700, "open": "89990",
         "high": "90020", "low": "89980", "close": "90010", "volume": "10"},
        {"symbol": "BTCUSD", "time": 1763568000, "open": "90010",
         "high": "90050", "low": "89990", "close": "90040", "volume": "12"},
    ],
}


class FixtureTransport:
    def __init__(self):
        self.calls = []

    def __call__(self, url):
        self.calls.append(url)
        path = url.split("?", 1)[0].replace(dc.BASE_URL, "")
        mapping = {
            "/v2/products": PRODUCTS,
            "/v2/tickers": TICKERS,
            "/v2/orderbook/BTCUSD": BOOK,
            "/v2/chart/history": CANDLES,
        }
        return json.dumps(mapping[path])


class FixtureConnection:
    def __init__(self):
        self.sent = []
        self.messages = [
            json.dumps({"type": "v2/ticker",
                        "data": TICKERS["result"]["BTCUSD"]}),
            json.dumps({"type": "l2_updates", "data": BOOK["result"]}),
            json.dumps({"type": "candlestick_5m",
                        "data": CANDLES["result"][-1]}),
        ]
        self.closed = False

    def send_text(self, text):
        self.sent.append(text)

    def recv_text(self):
        return self.messages.pop(0)

    def close(self):
        self.closed = True


class SyntheticPipelineTests(unittest.TestCase):
    def test_rest_pipeline_normalizes_all_public_payloads(self):
        transport = FixtureTransport()
        client = dc.DeltaPublicClient(transport=transport)
        products = client.fetch_products()
        tickers = client.fetch_tickers()
        book = client.fetch_orderbook("BTCUSD")
        candles = client.fetch_candles("BTCUSD", 1763567000, 1763569000)

        self.assertEqual(products[0].underlying, "BTC")
        self.assertEqual(products[0].contract_multiplier, Decimal("0.001"))
        self.assertEqual(products[1].underlying, "ETH")
        self.assertEqual(products[1].strike_price_micro_usdt, 3_200_000_000)
        self.assertEqual(tickers[0].mark_price_micro_usdt, 90_000_500_000)
        self.assertEqual(book.bids[0].size_contracts, 3)
        self.assertEqual(len(candles), 2)
        self.assertEqual(candles[-1].candle_open_at, "2025-11-19T16:00:00.000Z")
        self.assertTrue(all(call.startswith(dc.BASE_URL) for call in transport.calls))

    def test_websocket_pipeline_normalizes_and_subscribes(self):
        connection = FixtureConnection()
        events = []
        feed = dc.DeltaWebSocketFeed(
            ["v2/ticker", "l2_updates", "candlestick_5m"], ["BTCUSD"],
            connection=connection, on_event=events.append)
        self.assertEqual(feed.run(max_messages=3), 3)
        subscription = json.loads(connection.sent[0])
        self.assertEqual(subscription["type"], "subscribe")
        self.assertEqual(
            [item["name"] for item in subscription["payload"]["channels"]],
            ["v2/ticker", "l2_updates", "candlestick_5m"])
        self.assertEqual(len(events), 3)
        self.assertIsInstance(events[0], dc.Ticker)
        self.assertIsInstance(events[1], dc.OrderBook)
        self.assertIsInstance(events[2], dc.Candle)
        self.assertTrue(connection.closed)

    def test_integer_models_contain_no_float_money(self):
        transport = FixtureTransport()
        client = dc.DeltaPublicClient(transport=transport)
        for item in client.fetch_tickers():
            for value in (item.mark_price_micro_usdt,
                          item.index_price_micro_usdt,
                          item.best_bid_micro_usdt,
                          item.best_ask_micro_usdt):
                self.assertTrue(value is None or isinstance(value, int))
        for candle in client.fetch_candles("BTCUSD", 1, 2):
            for value in (candle.open_micro_usdt, candle.high_micro_usdt,
                          candle.low_micro_usdt, candle.close_micro_usdt,
                          candle.volume_micro_usdt):
                self.assertIsInstance(value, int)


if __name__ == "__main__":
    unittest.main()
