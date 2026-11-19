"""Constitution Article IV §4.6 — Liquidity Gate L-1 … L-7."""
from __future__ import annotations

import datetime as dt
import pathlib
import tempfile
import unittest
from decimal import Decimal
from unittest import mock

from app import db
from app.adapters import delta_client
from app.adapters.delta_client import Ticker
from app.domain import regimes, triggers
from app.engine import matcher, pipeline

UTC = dt.timezone.utc
INDEX = 100_000_000          # 100 USDT underlying index
MICRO = 1_000_000
USDT_50K = 50_000 * MICRO
USDT_250K = 250_000 * MICRO
USDT_1M = 1_000_000 * MICRO
USDT_5M = 5_000_000 * MICRO

STAMP = "2026-11-19T12:00:00.000Z"


def ticker(symbol="C-BTC-100000-261231", bid=99_000, ask=100_000,
           index=INDEX, turnover=USDT_1M, oi=USDT_50K,
           bid_size=1_000, ask_size=1_000, **overrides):
    values = dict(
        symbol=symbol,
        mark_price_micro_usdt=100_000,
        index_price_micro_usdt=index,
        best_bid_micro_usdt=bid,
        best_ask_micro_usdt=ask,
        timestamp=STAMP,
        delta=Decimal("0.5"),
        vega_micro_usdt=1_000_000,
        iv=Decimal("0.5"),
        turnover_24h_micro_usdt=turnover,
        open_interest_micro_usdt=oi,
        bid_size_contracts=bid_size,
        ask_size_contracts=ask_size,
    )
    values.update(overrides)
    return Ticker(**values)


def book(symbol="C-BTC-100000-261231", bid=99_000, ask=100_000, size=1_000):
    return matcher.OrderBook(
        symbol, bids=(matcher.BookLevel(bid, size),),
        asks=(matcher.BookLevel(ask, size),))


class GateTestCase(unittest.TestCase):
    def setUp(self):
        self.gate = pipeline.LiquidityGate()
        self.tk = ticker()

    def leg(self, **kwargs):
        tk = kwargs.pop("ticker", self.tk)
        if "bid" in kwargs or "ask" in kwargs:
            tk = ticker(
                symbol=tk.symbol,
                bid=kwargs.pop("bid", tk.best_bid_micro_usdt),
                ask=kwargs.pop("ask", tk.best_ask_micro_usdt),
                index=kwargs.pop("index", tk.index_price_micro_usdt),
                turnover=tk.turnover_24h_micro_usdt,
                oi=tk.open_interest_micro_usdt,
                bid_size=tk.bid_size_contracts,
                ask_size=tk.ask_size_contracts)
        params = dict(
            symbol="C-BTC-100000-261231", ticker=tk,
            book=book(), quantity=1, index_micro_usdt=INDEX,
            expiry_turnover_micro_usdt=USDT_1M,
            expiry_oi_micro_usdt=USDT_250K)
        params.update(kwargs)
        return self.gate.option_leg(**params)


class OptionLegGateTests(GateTestCase):
    def test_clean_leg_is_approved(self):
        verdict = self.leg()
        self.assertTrue(verdict.approved, verdict.reason)

    def test_missing_or_inverted_quote_is_l2(self):
        self.assertEqual(self.leg(bid=None).gate_id, "L-2")
        self.assertEqual(self.leg(bid=100_000, ask=100_000).gate_id, "L-2")

    def test_spread_is_measured_against_notional_not_premium(self):
        # 5 bps of a 100 USDT index is 50,000 micro-USDT of premium spread.
        self.assertTrue(self.leg(bid=50_000, ask=100_000).approved)
        # One micro more fails closed.
        self.assertEqual(
            self.leg(bid=49_999, ask=100_000).gate_id, "L-3")

    def test_missing_index_fails_closed(self):
        self.assertEqual(self.leg(index_micro_usdt=0).gate_id, "L-3")

    def test_top_of_book_size_must_cover_quantity(self):
        thin_ticker = ticker(bid_size=0, ask_size=0)
        thin_book = book(size=0)
        self.assertEqual(
            self.leg(ticker=thin_ticker, book=thin_book, quantity=1).gate_id,
            "L-4")

    def test_ticker_quote_size_is_the_accepted_fallback(self):
        verdict = self.leg(book=None, quantity=1)
        self.assertTrue(verdict.approved, verdict.reason)

    def test_expiry_turnover_and_oi_floors(self):
        self.assertEqual(
            self.leg(expiry_turnover_micro_usdt=USDT_1M - 1).gate_id, "L-5")
        self.assertEqual(
            self.leg(expiry_oi_micro_usdt=USDT_250K - 1).gate_id, "L-5")

    def test_leg_open_interest_floor(self):
        self.assertEqual(
            self.gate.leg_open_interest("X", ticker(oi=USDT_50K - 1),
                                        USDT_1M).gate_id, "L-6")
        self.assertTrue(
            self.gate.leg_open_interest("X", ticker(oi=USDT_50K),
                                        USDT_1M).approved)

    def test_missing_leg_oi_fails_closed(self):
        missing = ticker(oi=None)
        self.assertEqual(
            self.gate.leg_open_interest("X", missing, USDT_1M).gate_id, "L-6")

    def test_lmax_ratio_can_lower_the_floor(self):
        # 25% of a 40,000 micro-USDT L_max is 10,000 micro.
        small = ticker(oi=10_000)
        self.assertTrue(
            self.gate.leg_open_interest("X", small, 40_000).approved)
        self.assertEqual(
            self.gate.leg_open_interest("X", ticker(oi=9_999), 40_000).gate_id,
            "L-6")


class PerpetualGateTests(unittest.TestCase):
    def setUp(self):
        self.gate = pipeline.LiquidityGate()
        self.tk = ticker(symbol="SOLUSD", bid=991_000, ask=992_000,
                         index=100_000_000, turnover=USDT_5M,
                         oi=USDT_1M)

    def test_clean_perp_passes(self):
        self.assertTrue(self.gate.perpetual("SOLUSD", self.tk, 10).approved)

    def test_turnover_and_oi_floors(self):
        self.assertEqual(
            self.gate.perpetual(
                "SOLUSD", ticker(symbol="SOLUSD", bid=991_000, ask=992_000,
                                 turnover=USDT_5M - 1, oi=USDT_1M), 0).gate_id,
            "L-7")
        self.assertEqual(
            self.gate.perpetual(
                "SOLUSD", ticker(symbol="SOLUSD", bid=991_000, ask=992_000,
                                 turnover=USDT_5M, oi=USDT_1M - 1), 0).gate_id,
            "L-7")

    def test_funding_bound(self):
        self.assertTrue(self.gate.perpetual("SOLUSD", self.tk, 50_000).approved)
        self.assertEqual(
            self.gate.perpetual("SOLUSD", self.tk, 50_001).gate_id, "L-7")
        self.assertEqual(
            self.gate.perpetual("SOLUSD", self.tk, -50_001).gate_id, "L-7")

    def test_missing_liquidity_fails_closed(self):
        missing = ticker(symbol="SOLUSD", turnover=None, oi=None)
        self.assertEqual(
            self.gate.perpetual("SOLUSD", missing, 0).gate_id, "L-7")


class UnderlyingTokenTests(unittest.TestCase):
    def test_prefix_collisions_are_not_filed_as_eth(self):
        for asset in ("ETHFI", "ETHBTC", "ETHFIUSD"):
            raw = {
                "symbol": asset + "USD",
                "contract_type": "perpetual_futures",
                "underlying_asset": {"symbol": asset},
                "settling_asset": {"symbol": "USD"},
                "tick_size": "0.0001",
                "contract_value": "1",
            }
            with self.assertRaises(delta_client.NormalizationError):
                delta_client.normalize_instrument(raw)

    def test_authorised_hedge_underlyings_normalise(self):
        for asset in ("BTC", "ETH", "SOL", "XRP"):
            raw = {
                "symbol": asset + "USD",
                "contract_type": "perpetual_futures",
                "underlying_asset": {"symbol": asset},
                "settling_asset": {"symbol": "USD"},
                "tick_size": "0.0001",
                "contract_value": "1",
            }
            self.assertEqual(
                delta_client.normalize_instrument(raw).underlying, asset)

    def test_ticker_carries_liquidity_inputs(self):
        parsed = delta_client.normalize_ticker({
            "symbol": "BTCUSD",
            "mark_price": "62763.6",
            "spot_price": "62763.6",
            "turnover_usd": "1354406801.5",
            "oi_value_usd": "48512821.4",
            "quotes": {"best_bid": "62763.1", "best_ask": "62763.6",
                       "bid_size": "120", "ask_size": "80"},
            "timestamp": "2026-11-18T17:57:40Z",
        })
        self.assertEqual(parsed.turnover_24h_micro_usdt,
                         1_354_406_801_500_000)
        self.assertEqual(parsed.open_interest_micro_usdt, 48_512_821_400_000)
        self.assertEqual(parsed.bid_size_contracts, 120)
        self.assertEqual(parsed.ask_size_contracts, 80)


class ResolverGateTests(unittest.TestCase):
    def setUp(self):
        self._raw = tempfile.TemporaryDirectory()
        self.conn = db.initialise(pathlib.Path(self._raw.name) / "sandwich.db")
        for name, strike in (("C-BTC-100000-261231", 100_000_000),
                             ("C-BTC-101000-261231", 101_000_000)):
            self.conn.execute(
                "INSERT OR REPLACE INTO instruments (instrument_symbol,"
                " underlying, instrument_type, settlement_currency,"
                " tick_size_micro_usdt, strike_price_micro_usdt, lot_size,"
                " contract_multiplier, expiry_at, is_active)"
                " VALUES (?,?,?,?,?,?,?,?,?,1)",
                (name, "BTC", "CALL", "USDT", 100_000, strike, 1,
                 100_000, "2026-12-31T08:00:00.000Z"))

    def tearDown(self):
        self.conn.close()
        self._raw.cleanup()

    def resolve(self, tickers):
        resolver = pipeline.ForwardProposalResolver(
            self.conn, tickers=tickers)
        resolver.current_time_utc = dt.datetime.now(UTC)
        permissive = triggers.TriggerSpec(("test",), (lambda view: True,))
        with mock.patch.object(pipeline.triggers, "trigger_for",
                               return_value=permissive):
            proposals = resolver.resolve_candidate_proposals(
                self._regime(), {}, self._oracle(), ["STRAT-01"],
                market_views={"BTC": object(), "ETH": object()})
        return proposals, resolver.drain_rejections()

    def _regime(self):
        return regimes.RegimeEvaluation(
            regime_id="REG-01", regime_name="STRONG_BULL_TREND",
            gate_matched="G3", bar_count=200, adx=Decimal(30),
            plus_di=Decimal(20), minus_di=Decimal(5), ema_20=Decimal(100),
            ema_slope=Decimal(1), atr_14=Decimal(10),
            atr_percentile=Decimal(50), bbw_percentile=Decimal(50),
            in_squeeze=False)

    def _oracle(self):
        from app.domain import sentinel
        return sentinel.OracleState(
            mark_price_micro_usdt=INDEX, index_price_micro_usdt=INDEX,
            age_seconds=Decimal("1"))

    def test_liquid_chain_resolves(self):
        names = ("C-BTC-100000-261231", "C-BTC-101000-261231")
        tickers = {name: ticker(symbol=name, oi=USDT_250K) for name in names}
        proposals, rejections = self.resolve(tickers)
        self.assertEqual(len(proposals), 1)
        self.assertEqual(rejections, [])

    def test_illiquid_chain_is_skipped_and_recorded(self):
        names = ("C-BTC-100000-261231", "C-BTC-101000-261231")
        tickers = {name: ticker(symbol=name, oi=0, turnover=0)
                   for name in names}
        proposals, rejections = self.resolve(tickers)
        self.assertEqual(proposals, [])
        self.assertTrue(rejections)
        self.assertEqual(rejections[0]["gate_id"], "L-5")

    def test_expiry_inside_settlement_buffer_is_not_tradable(self):
        soon = (dt.datetime.now(UTC) + dt.timedelta(minutes=10))
        self.conn.execute("UPDATE instruments SET expiry_at = ?",
                          (soon.strftime("%Y-%m-%dT%H:%M:%S.000Z"),))
        names = ("C-BTC-100000-261231", "C-BTC-101000-261231")
        tickers = {name: ticker(symbol=name) for name in names}
        proposals, _ = self.resolve(tickers)
        self.assertEqual(proposals, [])


if __name__ == "__main__":
    unittest.main()
