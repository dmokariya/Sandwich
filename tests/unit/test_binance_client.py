"""Public Binance adapter discovery, normalization and capability tests."""
from __future__ import annotations

import json
import unittest
from decimal import Decimal

from app.adapters import binance_client as bc
from app.adapters import delta_client as dc
from app.domain import venue


def spot_exchange_info(symbol="BTCUSDT", status="TRADING"):
    return {
        "symbols": [{
            "symbol": symbol, "status": status, "baseAsset": "BTC",
            "quoteAsset": "USDT", "isSpotTradingAllowed": True,
            "baseAssetPrecision": 8, "quotePrecision": 8,
            "filters": [
                {"filterType": "PRICE_FILTER", "tickSize": "0.01"},
                {"filterType": "LOT_SIZE", "stepSize": "0.00001",
                 "minQty": "0.00001"},
            ],
        }]
    }


def futures_exchange_info(symbol="BTCUSDT", contract="PERPETUAL"):
    return {
        "symbols": [{
            "symbol": symbol, "contractType": contract, "status": "TRADING",
            "baseAsset": "BTC", "quoteAsset": "USDT",
            "requiredMarginPercent": "5.0000",
            "maintMarginPercent": "2.5000", "liquidationFee": "0.0125",
            "quantityPrecision": 3,
            "deliveryDate": 4133404800000,
            "filters": [
                {"filterType": "PRICE_FILTER", "tickSize": "0.10"},
                {"filterType": "LOT_SIZE", "stepSize": "0.001",
                 "minQty": "0.001"},
            ],
        }]
    }


def ticker(symbol="BTCUSDT", price="62000.00"):
    return {
        "symbol": symbol, "lastPrice": price, "bidPrice": price,
        "askPrice": price, "bidQty": "1.5", "askQty": "2.0",
        "quoteVolume": "1250000000", "closeTime": 1795126896378,
    }


def fake_transport(payloads):
    def call(url):
        path = url.split("?", 1)[0].replace(bc.SPOT_BASE, "").replace(
            bc.FUTURES_BASE, "")
        path = path.replace("https://api.binance.com", "").replace(
            "https://fapi.binance.com", "")
        return json.dumps(payloads[path])
    return call


class BinanceAdapterTests(unittest.TestCase):
    def test_spot_products_and_tickers_are_normalized(self):
        client = bc.BinancePublicClient(bc.SPOT, transport=fake_transport({
            "/api/v3/exchangeInfo": spot_exchange_info(),
            "/api/v3/ticker/24hr": [ticker()],
        }))
        spec = client.fetch_products()[0]
        self.assertEqual(spec.symbol, "BINANCE_SPOT:BTCUSDT")
        self.assertEqual(spec.exchange, "BINANCE_SPOT")
        self.assertEqual(spec.instrument_type, "SPOT")
        self.assertEqual(spec.lot_size, 1_000)  # 0.00001 base in 1e-8 units
        self.assertEqual(spec.tick_size_micro_usdt, 10_000)
        tick = client.fetch_tickers()[0]
        self.assertEqual(tick.mark_price_micro_usdt, 62_000_000_000)
        self.assertEqual(tick.exchange, "BINANCE_SPOT")

    def test_futures_margin_funding_and_dated_contracts(self):
        client = bc.BinancePublicClient(bc.FUTURES, transport=fake_transport({
            "/fapi/v1/exchangeInfo": futures_exchange_info(),
            "/fapi/v1/premiumIndex": {
                "symbol": "BTCUSDT", "markPrice": "62000", "indexPrice": "62010",
                "lastFundingRate": "0.00005151", "time": 1795126898000},
            "/fapi/v1/ticker/24hr": [ticker()],
        }))
        spec = client.fetch_products()[0]
        self.assertEqual(spec.instrument_type, "PERP")
        self.assertEqual(spec.initial_margin_e8, 5_000_000)
        self.assertEqual(spec.maintenance_margin_e8, 2_500_000)
        self.assertEqual(spec.liquidation_fee_e8, 1_250_000)
        tick = client.fetch_tickers()[0]
        self.assertEqual(tick.funding_rate_e8, 5_151)
        dated = bc.BinancePublicClient(bc.FUTURES, transport=fake_transport({
            "/fapi/v1/exchangeInfo": futures_exchange_info(
                contract="CURRENT_QUARTER"),
        }))
        self.assertEqual(dated.fetch_products()[0].instrument_type, "FUTURE")

    def test_non_trading_listing_is_not_eligible(self):
        client = bc.BinancePublicClient(bc.SPOT, transport=fake_transport({
            "/api/v3/exchangeInfo": spot_exchange_info(status="BREAK"),
        }))
        self.assertEqual(client.fetch_products(), ())

    def test_private_route_is_rejected_before_transport(self):
        client = bc.BinancePublicClient(bc.SPOT, transport=lambda url: "{}")
        with self.assertRaises(dc.ReadOnlyViolation):
            client.get_json("/api/v3/order")

    def test_capability_matrix_is_exchange_qualified(self):
        spot = bc.BinancePublicClient(bc.SPOT, transport=fake_transport({
            "/api/v3/exchangeInfo": spot_exchange_info(),
        })).fetch_products()
        futures = bc.BinancePublicClient(bc.FUTURES, transport=fake_transport({
            "/fapi/v1/exchangeInfo": futures_exchange_info(),
        })).fetch_products()
        matrix = venue.capability_matrix(tuple(spot) + tuple(futures))
        rows = {(row["exchange"], row["instrument_class"], row["underlying"])
                for row in matrix["rows"] if row["available"]}
        self.assertIn(("BINANCE_SPOT", "SPOT", "BTC"), rows)
        self.assertIn(("BINANCE_FUTURES", "PERP", "BTC"), rows)


if __name__ == "__main__":
    unittest.main()
