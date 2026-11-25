"""Amendment 3.0 acceptance tests: partial fills, liquidation, ranking,
learning evidence and correlation risk."""
from __future__ import annotations

import datetime as dt
import json
import pathlib
import tempfile
import unittest
from unittest import mock
from decimal import Decimal

from app import db
from app.adapters import binance_client as bc
from app.adapters.delta_client import Ticker
from app.domain import sentinel
from app.engine import bootstrap, direct, learning, matcher, pipeline, position_manager

UTC = dt.timezone.utc
MICRO = 1_000_000
SYMBOL = "C-BTC-100000-261231"
EXPIRY = "2026-12-31T08:00:00.000Z"


def book(symbol=SYMBOL, bid=9_900, ask=10_000, size=1_000):
    return matcher.OrderBook(
        symbol, bids=(matcher.BookLevel(bid, size),),
        asks=(matcher.BookLevel(ask, size),))


def option_parent(trade_id="partial-1", quantity=1_000, size=100):
    return matcher.ParentOrder(
        parent_trade_id=trade_id, strategy_id="STRAT-01",
        regime_id="REG-01", settlement_currency="USDT",
        legs=(matcher.OrderLeg(
            instrument_symbol=SYMBOL, underlying="BTC", option_type="CALL",
            side="BUY", quantity=quantity, contract_multiplier_e8=100_000,
            strike_price_micro_usdt=100_000_000, lot_size=1,
            book=book(size=size), ltp_micro_usdt=1_000_000,
            underlying_mark_micro_usdt=100 * MICRO, expiry_at=EXPIRY),),
        margin_required_micro_usdt=1_000_000,
        r_contract_micro_usdt=1_000_000, r_plan_micro_usdt=500_000)


class PartialFillTests(unittest.TestCase):
    def setUp(self):
        self._raw = tempfile.TemporaryDirectory()
        self.conn = db.initialise(pathlib.Path(self._raw.name) / "sandwich.db")
        bootstrap.ensure_account(self.conn)
        self.conn.execute(
            "INSERT INTO instruments (instrument_symbol, exchange, underlying,"
            " instrument_type, settlement_currency, quote_currency,"
            " tick_size_micro_usdt, strike_price_micro_usdt, lot_size,"
            " contract_multiplier, expiry_at, is_active)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,1)",
            (SYMBOL, "DELTA_INDIA", "BTC", "CALL", "USDT", "USDT", 100_000,
             100_000_000, 1, 100_000, EXPIRY))

    def tearDown(self):
        self.conn.close()
        self._raw.cleanup()

    def test_option_parent_scales_all_legs_and_records_partial(self):
        result = matcher.execute_parent(
            self.conn, option_parent(size=100),
            matcher.MatcherConfig(allow_partial=True,
                                  illiquidity_step_bps_e8=0))
        self.assertTrue(result.fills[0].partial)
        self.assertEqual(result.fills[0].leg.quantity, 100)
        order = self.conn.execute(
            "SELECT status, quantity FROM orders WHERE trade_id='partial-1'"
        ).fetchone()
        self.assertEqual(tuple(order), ("PARTIALLY_FILLED", 100))
        position = self.conn.execute(
            "SELECT quantity FROM positions WHERE trade_id='partial-1'"
        ).fetchone()
        self.assertEqual(position[0], 100)

    def test_multileg_partial_uses_one_common_scale(self):
        first = option_parent("multi-partial", quantity=100, size=50)
        second_symbol = "C-BTC-101000-261231"
        second = matcher.OrderLeg(
            instrument_symbol=second_symbol, underlying="BTC",
            option_type="CALL", side="BUY", quantity=100,
            contract_multiplier_e8=100_000,
            strike_price_micro_usdt=101_000_000, lot_size=1,
            book=book(second_symbol, size=100), ltp_micro_usdt=1_000_000,
            underlying_mark_micro_usdt=100 * MICRO, expiry_at=EXPIRY)
        parent = matcher.ParentOrder(
            parent_trade_id="multi-partial", strategy_id="STRAT-03",
            regime_id="REG-01", settlement_currency="USDT",
            legs=(first.legs[0], second),
            margin_required_micro_usdt=1_000_000,
            r_contract_micro_usdt=1_000_000, r_plan_micro_usdt=500_000)
        result = matcher.execute_parent(
            self.conn, parent,
            matcher.MatcherConfig(allow_partial=True,
                                  illiquidity_step_bps_e8=0))
        self.assertEqual([fill.leg.quantity for fill in result.fills], [50, 50])
        quantities = [row[0] for row in self.conn.execute(
            "SELECT quantity FROM positions WHERE trade_id='multi-partial'"
            " ORDER BY id")]
        self.assertEqual(quantities, [50, 50])

    def test_direct_partial_fill_is_recorded(self):
        mark = 100 * MICRO
        parent = direct.DirectParent(
            parent_trade_id="direct-partial", strategy_id="STRAT-02",
            regime_id="REG-02",
            leg=direct.DirectLeg(
                instrument_symbol="BTCUSD", underlying="BTC",
                instrument_class="PERP", side="BUY", quantity=1_000,
                contract_multiplier_e8=100_000, lot_size=1,
                book=book("BTCUSD", mark - 1000, mark + 1000, size=100),
                mark_micro_usdt=mark),
            margin_required_micro_usdt=50 * MICRO,
            r_contract_micro_usdt=100 * MICRO,
            r_plan_micro_usdt=1 * MICRO,
            stop_price_micro_usdt=99 * MICRO,
            target_price_micro_usdt=102 * MICRO)
        result = direct.execute_direct(
            self.conn, parent,
            direct.DirectConfig(allow_partial=True,
                                min_fill_ratio_e8=10_000_000))
        self.assertTrue(result.fill.partial)
        self.assertEqual(result.fill.leg.quantity, 100)
        self.assertEqual(self.conn.execute(
            "SELECT status FROM orders WHERE trade_id='direct-partial'"
        ).fetchone()[0], "PARTIALLY_FILLED")


class LiquidationTests(unittest.TestCase):
    def test_liquidation_precedes_stop(self):
        snapshot = position_manager.PositionSnapshot(
            trade_id="liq", strategy_id="STRAT-02", regime_id="REG-02",
            instrument_class="PERP", underlying="BTC",
            opened_at=dt.datetime.now(UTC), expiry_at=None,
            entry_mark=100 * MICRO, exit_price=94 * MICRO,
            gross_micro_usdt=-6 * MICRO, gain_micro_usdt=-6 * MICRO,
            r_contract_micro_usdt=10 * MICRO,
            stop_amount_micro_usdt=5 * MICRO,
            target_amount_micro_usdt=10 * MICRO,
            stop_price=90 * MICRO, target_price=110 * MICRO,
            trail_arm=0, trail_distance=0, trail_enabled=False,
            liquidation_price=95 * MICRO, side="BUY", quantity=1_000,
            multiplier_e8=100_000, single_leg=True, metadata={})
        self.assertEqual(
            position_manager.decide(snapshot, dt.datetime.now(UTC)),
            position_manager.LIQUIDATION)


class LearningEvidenceTests(unittest.TestCase):
    def setUp(self):
        self._raw = tempfile.TemporaryDirectory()
        self.conn = db.initialise(pathlib.Path(self._raw.name) / "sandwich.db")

    def tearDown(self):
        self.conn.close()
        self._raw.cleanup()

    def seed(self, count=40):
        for index in range(count):
            day = 15 + (index % 5)
            net = 2_000_000 if index % 4 else -100_000
            learning.record_outcome(
                self.conn, "t-{0}".format(index), "STRAT-01",
                "BINANCE_SPOT:BTCUSDT", "BINANCE_SPOT", "LONG",
                "REG-01", "WIN" if net > 0 else "LOSS",
                net, net, 10_000, 0,
                "2026-11-{0:02d}T12:00:00.000Z".format(day))

    def test_statistics_are_idempotent_and_evidence_gated(self):
        self.seed()
        row = self.conn.execute(
            "SELECT observations, distinct_days, oos_observations,"
            " oos_net_micro_usdt FROM strategy_instrument_stats").fetchone()
        self.assertEqual(row[0], 40)
        self.assertEqual(row[1], 5)
        self.assertGreater(row[2], 0)
        self.assertGreater(row[3], 0)
        verdict = learning.promotion_eligible(
            self.conn, "STRAT-01", "BINANCE_SPOT:BTCUSDT", "LONG",
            "REG-01", "5m", "BINANCE_SPOT")
        self.assertTrue(verdict["eligible"], verdict)
        learning.record_outcome(
            self.conn, "t-0", "STRAT-01", "BINANCE_SPOT:BTCUSDT",
            "BINANCE_SPOT", "LONG", "REG-01", "WIN",
            2_000_000, 2_000_000, 0, 0, "2026-11-15T12:00:00.000Z")
        self.assertEqual(self.conn.execute(
            "SELECT observations FROM strategy_instrument_stats"
        ).fetchone()[0], 40)

    def test_negative_expectancy_is_not_promoted(self):
        for index in range(40):
            learning.record_outcome(
                self.conn, "loss-{0}".format(index), "STRAT-02",
                "BINANCE_FUTURES:BTCUSDT", "BINANCE_FUTURES", "SHORT",
                "REG-02", "LOSS", -1_000_000, -1_000_000, 0, 0,
                "2026-11-{0:02d}T12:00:00.000Z".format(15 + index % 5))
        verdict = learning.promotion_eligible(
            self.conn, "STRAT-02", "BINANCE_FUTURES:BTCUSDT", "SHORT",
            "REG-02", "5m", "BINANCE_FUTURES")
        self.assertFalse(verdict["eligible"])
        self.assertEqual(verdict["reason"],
                         "NEGATIVE_AFTER_COST_EXPECTANCY")

    def test_out_of_sample_partition(self):
        self.seed()
        metrics = learning.out_of_sample_validation(
            self.conn, "STRAT-01", "BINANCE_SPOT:BTCUSDT", "LONG",
            "REG-01", "5m", "BINANCE_SPOT")
        self.assertEqual(metrics["status"], "OK")
        self.assertEqual(metrics["in_sample"]["n"] + metrics["out_of_sample"]["n"],
                         metrics["n"])
        self.assertIn("oos_positive", metrics)


class CorrelationRiskTests(unittest.TestCase):
    def test_single_underlying_exposure_is_a_veto(self):
        config = sentinel.SentinelConfig(
            max_underlying_exposure_pct=Decimal("0.10"))
        candidate = sentinel.CandidateSnapshot(
            candidate_id="c", strategy_id="STRAT-01", underlying="BTC",
            margin_required_atomic=1_000_000,
            delta_candidate=Decimal("0.5"),
            vega_candidate_micro_usdt=0, r_contract_atomic=1_000_000,
            underlying_notional_atomic=2_000_000_000)
        portfolio = sentinel.PortfolioState(
            equity_start_of_day_atomic=10_000_000_000,
            current_equity_atomic=10_000_000_000,
            peak_equity_atomic=10_000_000_000,
            realized_pnl_atomic=0, unrealized_pnl_atomic=0,
            margin_committed_atomic=0, wallet_balance_atomic=10_000_000_000,
            open_positions_count=0, open_positions_by_strategy={},
            net_delta_by_underlying={}, tail_risk_by_underlying={},
            gross_exposure_by_underlying={"BTC": 500_000_000},
            available_cash_atomic=10_000_000_000)
        decision = sentinel.evaluate(
            candidate, portfolio,
            sentinel.OracleState(100, 100, Decimal("1")), config)
        self.assertFalse(decision.authorized)
        self.assertEqual(decision.gate_id, "GATE-10")


class ListingUpdateTests(unittest.TestCase):
    def test_new_listing_appears_and_suspended_product_disappears(self):
        state = {"symbols": [{
            "symbol": "BTCUSDT", "status": "TRADING", "baseAsset": "BTC",
            "quoteAsset": "USDT", "isSpotTradingAllowed": True,
            "filters": [
                {"filterType": "PRICE_FILTER", "tickSize": "0.01"},
                {"filterType": "LOT_SIZE", "stepSize": "0.00001",
                 "minQty": "0.00001"}]}]}

        def transport(url):
            return json.dumps(state)

        client = bc.BinancePublicClient(bc.SPOT, transport=transport)
        self.assertEqual(len(client.fetch_products()), 1)
        state["symbols"][0]["status"] = "BREAK"
        self.assertEqual(len(client.fetch_products()), 0)
        state["symbols"][0]["status"] = "TRADING"
        state["symbols"][0]["symbol"] = "ETHUSDT"
        state["symbols"][0]["baseAsset"] = "ETH"
        products = client.fetch_products()
        self.assertEqual(products[0].symbol, "BINANCE_SPOT:ETHUSDT")


if __name__ == "__main__":
    unittest.main()


class MultiVenueResolverTests(unittest.TestCase):
    def setUp(self):
        self._raw = tempfile.TemporaryDirectory()
        self.conn = db.initialise(pathlib.Path(self._raw.name) / "sandwich.db")
        from app.domain import regimes, sentinel
        from app.engine import pipeline
        from app.adapters.delta_client import Ticker
        self.pipeline = pipeline
        self.regimes = regimes
        self.sentinel = sentinel
        self.Ticker = Ticker

    def tearDown(self):
        self.conn.close()
        self._raw.cleanup()

    def test_binance_spot_candidate_uses_its_own_exchange(self):
        symbol = "BINANCE_SPOT:BNBUSDT"
        self.conn.execute(
            "INSERT INTO instruments (instrument_symbol, exchange, underlying,"
            " instrument_type, settlement_currency, quote_currency,"
            " base_currency, tick_size_micro_usdt, lot_size,"
            " min_order_size_units, contract_multiplier, is_active)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,1)",
            (symbol, "BINANCE_SPOT", "BNB", "SPOT", "USDT", "USDT", "BNB",
             1_000, 1_000_000, 1_000_000, 1))
        ticker = self.Ticker(
            symbol=symbol, mark_price_micro_usdt=600 * MICRO,
            index_price_micro_usdt=600 * MICRO, best_bid_micro_usdt=599_990_000,
            best_ask_micro_usdt=600_010_000,
            timestamp="2026-11-19T12:00:00.000Z",
            turnover_24h_micro_usdt=20_000_000_000_000,
            open_interest_micro_usdt=0, bid_size_contracts=1_000_000,
            ask_size_contracts=1_000_000, exchange="BINANCE_SPOT")
        resolver = self.pipeline.ForwardProposalResolver(
            self.conn, tickers={symbol: ticker},
            directions={"STRAT-01": "CALL"})
        resolver.current_time_utc = dt.datetime(2026, 11, 19, 12, 0, tzinfo=UTC)
        assessment = type("A", (), {
            "state": "BULLISH", "confidence": 70, "direction": "CALL",
            "observations": (), "indicators": {},
            "candle_open_at": "2026-11-19T11:55:00.000Z"})()
        regime = self.regimes.RegimeEvaluation(
            regime_id="REG-01", regime_name="BULL", gate_matched="G3",
            bar_count=200, adx=Decimal(30), plus_di=Decimal(20),
            minus_di=Decimal(5), ema_20=Decimal(100), ema_slope=Decimal(1),
            atr_14=Decimal(1), atr_percentile=Decimal(50),
            bbw_percentile=Decimal(50), in_squeeze=False)
        with mock.patch.object(
                self.pipeline.triggers, "trigger_for",
                return_value=self.pipeline.triggers.TriggerSpec(
                    ("all",), (lambda view: True,))):
            proposals = resolver.resolve_candidate_proposals(
                regime, {symbol: book(symbol, 599_990_000, 600_010_000,
                                      size=1_000_000)},
                self.sentinel.OracleState(600 * MICRO, 600 * MICRO,
                                          Decimal("1")),
                ["STRAT-01"],
                market_views={"BINANCE_SPOT:BNB": object()},
                assessments={"BINANCE_SPOT:BNB": assessment},
                regime_by_underlying={"BINANCE_SPOT:BNB": regime})
        direct = [p for p in proposals if p.strategy_id == "STRAT-01"]
        self.assertEqual(len(direct), 1)
        self.assertEqual(direct[0].snapshot.exchange, "BINANCE_SPOT")
        self.assertEqual(direct[0].direct_parent.leg.exchange,
                         "BINANCE_SPOT")


if __name__ == "__main__":
    unittest.main()


class PersistenceAndDynamicUniverseTests(unittest.TestCase):
    def setUp(self):
        self._raw = tempfile.TemporaryDirectory()
        self.conn = db.initialise(pathlib.Path(self._raw.name) / "sandwich.db")
        bootstrap.ensure_account(self.conn)
        from app.domain import wallet
        wallet.ensure_wallets(self.conn)
        self._wallet = wallet

    def tearDown(self):
        self.conn.close()
        self._raw.cleanup()

    def _spec(self, symbol, tick=1_000, exchange="FAKE", quote="USDT"):
        from app.adapters import delta_client as dc
        from decimal import Decimal
        return dc.InstrumentSpec(
            symbol=symbol, underlying="BTC", instrument_type="SPOT",
            settlement_currency="USDT", tick_size_micro_usdt=tick,
            strike_price_micro_usdt=None, lot_size=1,
            contract_multiplier=Decimal("0.00000001"), expiry_at=None,
            quote_currency=quote, exchange=exchange, base_currency="BTC",
            min_order_size=Decimal("0.00000001"), quantity_precision=8)

    def test_invalid_product_does_not_roll_back_valid_products(self):
        from app.orchestrator import Orchestrator
        from app.domain import sentinel, venue
        from app.engine import matcher
        from app.adapters import delta_client as dc

        class FakeClient:
            exchange = "FAKE"

            def fetch_products(self):
                return (self.valid, self.invalid)

            def fetch_tickers(self):
                return (dc.Ticker(
                    symbol="FAKE:GOOD", mark_price_micro_usdt=100_000_000,
                    index_price_micro_usdt=100_000_000,
                    best_bid_micro_usdt=99_000_000,
                    best_ask_micro_usdt=101_000_000,
                    timestamp="2026-11-20T12:00:00.000Z",
                    exchange="FAKE"),)

            def fetch_ticker(self, symbol):
                return self.fetch_tickers()[0]

        client = FakeClient()
        client.valid = self._spec("FAKE:GOOD")
        client.invalid = self._spec("FAKE:BAD", tick=0)
        orchestrator = Orchestrator(
            self.conn, ["FAKE:GOOD"], sentinel.SentinelConfig(),
            matcher.MatcherConfig(), clients={"FAKE": client},
            primary_symbol="FAKE:GOOD")
        orchestrator._sync_instruments()
        symbols = {row[0] for row in self.conn.execute(
            "SELECT instrument_symbol FROM instruments")}
        self.assertIn("FAKE:GOOD", symbols)
        self.assertNotIn("FAKE:BAD", symbols)
        rejection = self.conn.execute(
            "SELECT reason FROM instrument_rejections"
            " WHERE instrument_symbol='FAKE:BAD'").fetchone()
        self.assertEqual(rejection[0], "INVALID_TICK_SIZE")
        # Idempotent re-discovery does not duplicate.
        orchestrator._sync_instruments()
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM instruments WHERE instrument_symbol='FAKE:GOOD'"
        ).fetchone()[0], 1)

    def test_failed_venue_keeps_its_instruments_and_error(self):
        from app.orchestrator import Orchestrator
        from app.domain import sentinel, venues
        from app.engine import matcher
        from app.adapters import delta_client as dc

        self.conn.execute(
            "INSERT INTO instruments (instrument_symbol, exchange, underlying,"
            " instrument_type, settlement_currency, quote_currency,"
            " base_currency, tick_size_micro_usdt, lot_size,"
            " contract_multiplier, is_active, trading_status)"
            " VALUES ('BTCUSD','DELTA_INDIA','BTC','PERP','USDT','USDT',"
            "'BTC',1,1,1,1,'operational')")

        class FailingClient:
            def fetch_products(self):
                raise dc.TransportError(
                    "TRANSPORT_ERROR", "response exceeds size limit")

        good_spec = self._spec(
            "BINANCE_SPOT:BNB_USDT", exchange="BINANCE_SPOT")

        class GoodClient:
            def __init__(self):
                self.spec = good_spec
                self.ticker = dc.Ticker(
                    symbol="BINANCE_SPOT:BNB_USDT",
                    mark_price_micro_usdt=100_000_000,
                    index_price_micro_usdt=100_000_000,
                    best_bid_micro_usdt=99_990_000,
                    best_ask_micro_usdt=100_010_000,
                    timestamp="2026-11-20T12:00:00.000Z",
                    exchange="BINANCE_SPOT")

            def fetch_products(self):
                return (self.spec,)

            def fetch_tickers(self):
                return (self.ticker,)

            def fetch_ticker(self, symbol):
                return self.ticker

        orchestrator = Orchestrator(
            self.conn, ["BTCUSD"], sentinel.SentinelConfig(),
            matcher.MatcherConfig(),
            clients={venues.DELTA: FailingClient(),
                     venues.BINANCE_SPOT: GoodClient()},
            primary_symbol="BTCUSD")
        orchestrator._sync_instruments()

        # A failed Delta fetch must not deactivate the Delta instruments.
        active = self.conn.execute(
            "SELECT is_active FROM instruments"
            " WHERE instrument_symbol='BTCUSD'").fetchone()[0]
        self.assertEqual(active, 1)

        status, error = self.conn.execute(
            "SELECT status, last_error FROM exchange_health"
            " WHERE exchange='DELTA_INDIA'").fetchone()
        self.assertEqual(status, "DEGRADED")
        self.assertIn("TransportError", error)
        self.assertNotIn("NO_PERSISTED_INSTRUMENTS", error)

        logged = self.conn.execute(
            "SELECT metadata_json FROM system_logs"
            " WHERE message='venue discovery failed'"
            " ORDER BY id DESC LIMIT 1").fetchone()
        self.assertIn('"exchange": "DELTA_INDIA"', logged[0])

    def test_dynamic_selection_exceeds_twenty_eight_instruments(self):
        from app.orchestrator import Orchestrator
        from app.domain import sentinel
        from app.engine import matcher
        from app.adapters import delta_client as dc
        for index in range(60):
            symbol = "BINANCE_SPOT:T{0}USDT".format(index)
            self.conn.execute(
                "INSERT INTO instruments (instrument_symbol, exchange, underlying,"
                " instrument_type, settlement_currency, quote_currency,"
                " base_currency, tick_size_micro_usdt, lot_size,"
                " contract_multiplier, is_active, trading_status)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,1,'operational')",
                (symbol, "BINANCE_SPOT", "T{0}".format(index), "SPOT",
                 "USDT", "USDT", "T{0}".format(index), 1, 1, 1))
        for index in range(40):
            symbol = "BINANCE_FUTURES:F{0}USDT".format(index)
            self.conn.execute(
                "INSERT INTO instruments (instrument_symbol, exchange, underlying,"
                " instrument_type, settlement_currency, quote_currency,"
                " base_currency, tick_size_micro_usdt, lot_size,"
                " contract_multiplier, is_active, trading_status)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,1,'operational')",
                (symbol, "BINANCE_FUTURES", "F{0}".format(index), "PERP",
                 "USDT", "USDT", "F{0}".format(index), 1, 1, 1))
        orchestrator = Orchestrator(
            self.conn, ["BTCUSD"], sentinel.SentinelConfig(),
            matcher.MatcherConfig())
        orchestrator.tickers = {}
        for index in range(60):
            symbol = "BINANCE_SPOT:T{0}USDT".format(index)
            orchestrator.tickers[symbol] = dc.Ticker(
                symbol=symbol, mark_price_micro_usdt=100_000_000,
                index_price_micro_usdt=100_000_000,
                best_bid_micro_usdt=99_990_000,
                best_ask_micro_usdt=100_010_000,
                timestamp="2026-11-20T12:00:00.000Z",
                turnover_24h_micro_usdt=10_000_000_000_000,
                open_interest_micro_usdt=0,
                bid_size_contracts=1_000, ask_size_contracts=1_000,
                exchange="BINANCE_SPOT")
        for index in range(40):
            symbol = "BINANCE_FUTURES:F{0}USDT".format(index)
            orchestrator.tickers[symbol] = dc.Ticker(
                symbol=symbol, mark_price_micro_usdt=100_000_000,
                index_price_micro_usdt=100_000_000,
                best_bid_micro_usdt=99_990_000,
                best_ask_micro_usdt=100_010_000,
                timestamp="2026-11-20T12:00:00.000Z",
                turnover_24h_micro_usdt=10_000_000_000_000,
                open_interest_micro_usdt=1_000_000_000_000,
                bid_size_contracts=1_000, ask_size_contracts=1_000,
                exchange="BINANCE_FUTURES")
        selected = orchestrator._select_dynamic_universe()
        self.assertGreaterEqual(len(selected), 28)
        self.assertLessEqual(len(selected), orchestrator._universe_limit)
        self.assertTrue(any(s.startswith("BINANCE_SPOT:") for s in selected))
        self.assertTrue(any(s.startswith("BINANCE_FUTURES:") for s in selected))

    def test_wallet_is_the_portfolio_cash_source_when_seeded(self):
        portfolio = bootstrap.build_portfolio(self.conn, {})
        self.assertIsNotNone(portfolio)
        total = sum(self._wallet.balance(self.conn, exchange, "USDT")
                    for exchange in self._wallet.DEFAULT_EXCHANGES)
        self.assertEqual(portfolio.wallet_balance_atomic, total)
        self.assertEqual(portfolio.wallet_balance_atomic, 10_000_000_000)


class ProfitFactorTests(unittest.TestCase):
    def test_profit_factor_uses_separate_gross_win_and_loss(self):
        raw = tempfile.TemporaryDirectory()
        conn = db.initialise(pathlib.Path(raw.name) / "sandwich.db")
        try:
            for index, net in enumerate((100_000_000, 100_000_000, -50_000_000)):
                learning.record_outcome(
                    conn, "pf-{0}".format(index), "STRAT-01",
                    "BINANCE_SPOT:BTCUSDT", "BINANCE_SPOT", "LONG",
                    "REG-01", "WIN" if net > 0 else "LOSS", net, net,
                    0, 0, "2026-11-{0:02d}T12:00:00.000Z".format(15 + index))
            rows = learning.snapshot(conn)["combinations"]
            item = rows[0]
            self.assertEqual(item["expectancy"]["profit_factor"], "4")
            self.assertEqual(item["expectancy"]["win_rate"],
                             "0.6666666666666666666666666667")
            self.assertEqual(item["gross_win_micro_usdt"], 200_000_000)
            self.assertEqual(item["gross_loss_micro_usdt"], 50_000_000)
            self.assertEqual(item["expectancy"]["avg_win_micro_usdt"],
                             "100000000")
            self.assertEqual(item["expectancy"]["avg_loss_micro_usdt"],
                             "50000000")
            self.assertIn("promotion", item)
            self.assertFalse(item["promotion"]["eligible"])
        finally:
            conn.close()
            raw.cleanup()


class StablecoinQuoteTests(unittest.TestCase):
    def test_usdc_and_fdusd_spot_entries_settle_in_paper_usdt(self):
        raw = tempfile.TemporaryDirectory()
        conn = db.initialise(pathlib.Path(raw.name) / "sandwich.db")
        bootstrap.ensure_account(conn)
        from app.domain import wallet
        wallet.ensure_wallets(conn)
        try:
            for index, quote in enumerate(("USDC", "FDUSD")):
                symbol = "BINANCE_SPOT:TST{0}".format(quote)
                mark = 100 * MICRO
                parent = direct.DirectParent(
                    parent_trade_id="stable-{0}".format(quote),
                    strategy_id="STRAT-01", regime_id="REG-01",
                    leg=direct.DirectLeg(
                        instrument_symbol=symbol, underlying="BTC",
                        instrument_class="SPOT", side="BUY", quantity=1_000,
                        contract_multiplier_e8=100_000,
                        lot_size=1,
                        book=book(symbol, mark - 1000, mark + 1000),
                        mark_micro_usdt=mark, quote_currency=quote,
                        exchange="BINANCE_SPOT"),
                    margin_required_micro_usdt=100 * MICRO,
                    r_contract_micro_usdt=100 * MICRO,
                    r_plan_micro_usdt=1 * MICRO,
                    stop_price_micro_usdt=99 * MICRO,
                    target_price_micro_usdt=102 * MICRO)
                result = direct.execute_direct(conn, parent)
                self.assertEqual(result.fill.leg.quote_currency, quote)
                close = direct.settle_direct(
                    conn, parent.parent_trade_id, 101 * MICRO,
                    exit_reason="TARGET")
                self.assertIsNotNone(close.r_multiple)
                metadata = conn.execute(
                    "SELECT metadata_json FROM positions WHERE trade_id=?",
                    (parent.parent_trade_id,)).fetchone()[0]
                self.assertIn('"quote_currency": "{0}"'.format(quote), metadata)
        finally:
            conn.close()
            raw.cleanup()


class NativeInrSpotTests(unittest.TestCase):
    def test_inr_entry_exit_restart_and_reconciliation(self):
        raw = tempfile.TemporaryDirectory()
        path = pathlib.Path(raw.name) / "sandwich.db"
        conn = db.initialise(path)
        bootstrap.ensure_account(conn)
        from app.domain import wallet
        wallet.ensure_wallets(conn)
        try:
            mark = 640_000_000  # 6,400,000 INR in paise
            symbol = "BTC_INR"
            parent = direct.DirectParent(
                parent_trade_id="inr-1", strategy_id="STRAT-01",
                regime_id="REG-01",
                leg=direct.DirectLeg(
                    instrument_symbol=symbol, underlying="BTC",
                    instrument_class="SPOT", side="BUY", quantity=1,
                    contract_multiplier_e8=10_000, lot_size=1,
                    book=book(symbol, mark - 10_000, mark + 10_000),
                    mark_micro_usdt=mark, quote_currency="INR"),
                margin_required_micro_usdt=100 * MICRO,
                r_contract_micro_usdt=100 * MICRO,
                r_plan_micro_usdt=1_000,
                stop_price_micro_usdt=mark - 20_000,
                target_price_micro_usdt=mark + 20_000,
                settlement_currency="INR")
            result = direct.execute_direct(conn, parent)
            self.assertEqual(result.fill.leg.quote_currency, "INR")
            row = conn.execute(
                "SELECT settlement_currency, entry_price_paise,"
                " entry_price_micro_usdt FROM positions WHERE trade_id='inr-1'"
            ).fetchone()
            self.assertEqual(tuple(row), ("INR", result.fill.fill_price_micro_usdt,
                                          None))
            open_ticker = Ticker(
                symbol=symbol, mark_price_micro_usdt=mark * 10_000,
                index_price_micro_usdt=mark * 10_000,
                best_bid_micro_usdt=mark * 10_000 - 1_000_000,
                best_ask_micro_usdt=mark * 10_000 + 1_000_000,
                timestamp="2026-11-20T12:00:00.000Z")
            open_recon = wallet.reconciliation(
                conn, 8_850, {symbol: open_ticker})
            self.assertTrue(open_recon["reconciled"], open_recon)
            close = direct.settle_direct(
                conn, "inr-1", 650_000_000, exit_reason="PROFIT_TARGET")
            self.assertGreater(close.net_realized_pnl_micro_usdt, 0)
            position = conn.execute(
                "SELECT settlement_currency, entry_price_paise,"
                " exit_price_paise, status FROM positions WHERE trade_id='inr-1'"
            ).fetchone()
            self.assertEqual(position[0], "INR")
            self.assertEqual(position[3], "CLOSED")
            self.assertEqual(conn.execute(
                "SELECT COUNT(*) FROM score_events WHERE trade_id='inr-1'"
            ).fetchone()[0], 1)
            wallet_total = wallet.cash_usdt_micro(conn, 8_850)
            self.assertGreater(wallet_total, 0)
            report = wallet.reconciliation(conn, 8_850)
            self.assertTrue(report["reconciled"], report)
            self.assertEqual(report["wallet_cash_micro_usdt"], wallet_total)
            self.assertEqual(report["account_cash_micro_usdt"],
                             report["usdt_cash_micro_usdt"])
            self.assertEqual(report["account_inr_paise"],
                             report["inr_cash_paise"])
            conn.close()
            conn = db.initialise(path)
            self.assertEqual(conn.execute(
                "SELECT status FROM positions WHERE trade_id='inr-1'"
            ).fetchone()[0], "CLOSED")
            self.assertEqual(wallet.cash_usdt_micro(conn, 8_850),
                             report["wallet_cash_micro_usdt"])
            self.assertTrue(wallet.reconciliation(conn, 8_850)["reconciled"])
        finally:
            conn.close()
            raw.cleanup()


class NativeInrResolverTests(unittest.TestCase):
    def test_delta_inr_spot_candidate_is_native_inr(self):
        raw = tempfile.TemporaryDirectory()
        conn = db.initialise(pathlib.Path(raw.name) / "sandwich.db")
        try:
            symbol = "BTC_INR"
            # A USD spot pair is listed first: the resolver must still route
            # the bullish native-INR strategy to BTC_INR, not BTCUSD.
            for name, quote, settlement in (
                    ("BTCUSD", "USDT", "USDT"), (symbol, "INR", "INR")):
                conn.execute(
                    "INSERT INTO instruments (instrument_symbol, exchange,"
                    " underlying, instrument_type, settlement_currency,"
                    " quote_currency, base_currency, tick_size_micro_usdt,"
                    " lot_size, contract_multiplier, is_active,"
                    " trading_status)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?,1,'operational')",
                    (name, "DELTA_INDIA", "BTC", "SPOT", settlement, quote,
                     "BTC", 100_000, 1, 100_000_000))
            mark = 6_400_000 * MICRO  # INR micro
            ticker = Ticker(
                symbol=symbol, mark_price_micro_usdt=mark,
                index_price_micro_usdt=mark,
                best_bid_micro_usdt=mark - 640_000_000,
                best_ask_micro_usdt=mark + 640_000_000,
                timestamp="2026-11-20T12:00:00.000Z",
                turnover_24h_micro_usdt=1_000_000_000_000_000,
                open_interest_micro_usdt=0, bid_size_contracts=1_000,
                ask_size_contracts=1_000)
            usd_mark = 64_000 * MICRO
            usd_ticker = Ticker(
                symbol="BTCUSD", mark_price_micro_usdt=usd_mark,
                index_price_micro_usdt=usd_mark,
                best_bid_micro_usdt=usd_mark - 1_000_000,
                best_ask_micro_usdt=usd_mark + 1_000_000,
                timestamp="2026-11-20T12:00:00.000Z",
                turnover_24h_micro_usdt=1_000_000_000_000_000,
                open_interest_micro_usdt=0, bid_size_contracts=1_000,
                ask_size_contracts=1_000)
            resolver = pipeline.ForwardProposalResolver(
                conn, tickers={symbol: ticker, "BTCUSD": usd_ticker},
                directions={"STRAT-01": "CALL"})
            resolver.current_time_utc = dt.datetime(2026, 11, 20, 12, 0, tzinfo=UTC)
            from app.domain import regimes, sentinel
            regime = regimes.RegimeEvaluation(
                regime_id="REG-01", regime_name="BULL", gate_matched="G3",
                bar_count=200, adx=Decimal(30), plus_di=Decimal(20),
                minus_di=Decimal(5), ema_20=Decimal(100),
                ema_slope=Decimal(1), atr_14=Decimal(1),
                atr_percentile=Decimal(50), bbw_percentile=Decimal(50),
                in_squeeze=False)
            assessment = type("A", (), {
                "state": "BULLISH", "confidence": 70, "direction": "CALL",
                "observations": (), "indicators": {},
                "candle_open_at": "2026-11-20T11:55:00.000Z"})()
            with mock.patch.object(
                    pipeline.triggers, "trigger_for",
                    return_value=pipeline.triggers.TriggerSpec(
                        ("all",), (lambda view: True,))):
                proposals = resolver.resolve_candidate_proposals(
                    regime,
                    {symbol: book(symbol, mark - 640_000_000,
                                  mark + 640_000_000, size=1_000_000),
                     "BTCUSD": book("BTCUSD", usd_mark - 1_000_000,
                                    usd_mark + 1_000_000, size=1_000_000)},
                    sentinel.OracleState(mark, mark, Decimal("1")),
                    ["STRAT-01"],
                    market_views={"DELTA_INDIA:BTC": object()},
                    assessments={"DELTA_INDIA:BTC": assessment},
                    regime_by_underlying={"DELTA_INDIA:BTC": regime})
            direct_proposals = [p for p in proposals if p.strategy_id == "STRAT-01"]
            self.assertEqual(len(direct_proposals), 1)
            parent = direct_proposals[0].direct_parent
            self.assertEqual(parent.settlement_currency, "INR")
            self.assertEqual(parent.leg.quote_currency, "INR")
            self.assertEqual(parent.leg.instrument_symbol, symbol)
            self.assertLess(parent.leg.mark_micro_usdt, 1_000_000_000)
        finally:
            conn.close()
            raw.cleanup()


class NativeInrExitTests(unittest.TestCase):
    def test_native_inr_position_managed_to_target(self):
        raw = tempfile.TemporaryDirectory()
        conn = db.initialise(pathlib.Path(raw.name) / "sandwich.db")
        bootstrap.ensure_account(conn)
        from app.domain import wallet
        wallet.ensure_wallets(conn)
        try:
            mark = 640_000_000
            symbol = "BTC_INR"
            parent = direct.DirectParent(
                parent_trade_id="inr-managed", strategy_id="STRAT-01",
                regime_id="REG-01",
                leg=direct.DirectLeg(
                    instrument_symbol=symbol, underlying="BTC",
                    instrument_class="SPOT", side="BUY", quantity=1,
                    contract_multiplier_e8=10_000, lot_size=1,
                    book=book(symbol, mark - 10_000, mark + 10_000),
                    mark_micro_usdt=mark, quote_currency="INR"),
                margin_required_micro_usdt=100 * MICRO,
                r_contract_micro_usdt=100 * MICRO,
                r_plan_micro_usdt=1_000,
                stop_price_micro_usdt=mark - 20_000,
                target_price_micro_usdt=mark + 20_000,
                settlement_currency="INR")
            direct.execute_direct(conn, parent)
            ticker = Ticker(
                symbol=symbol, mark_price_micro_usdt=650_000_000 * 10_000,
                index_price_micro_usdt=650_000_000 * 10_000,
                best_bid_micro_usdt=650_000_000 * 10_000 - 1_000_000,
                best_ask_micro_usdt=650_000_000 * 10_000 + 1_000_000,
                timestamp="2026-11-20T12:00:00.000Z")
            closed = position_manager.manage_open_positions(
                conn, {symbol: ticker},
                {symbol: book(symbol, 650_000_000 * 10_000 - 1_000_000,
                              650_000_000 * 10_000 + 1_000_000)},
                matcher.MatcherConfig(), direct.DirectConfig(),
                now=dt.datetime(2026, 11, 20, 12, 0, tzinfo=UTC))
            self.assertEqual(len(closed), 1)
            self.assertEqual(closed[0].reason, position_manager.TARGET)
            self.assertEqual(conn.execute(
                "SELECT status FROM positions WHERE trade_id='inr-managed'"
            ).fetchone()[0], "CLOSED")
        finally:
            conn.close()
            raw.cleanup()


class FillAnchoredPlanTests(unittest.TestCase):
    def test_slippage_cannot_put_target_below_a_long_fill(self):
        raw = tempfile.TemporaryDirectory()
        conn = db.initialise(pathlib.Path(raw.name) / "sandwich.db")
        bootstrap.ensure_account(conn)
        try:
            mark = 100_000_000
            parent = direct.DirectParent(
                parent_trade_id="slippage-plan", strategy_id="STRAT-01",
                regime_id="REG-01",
                leg=direct.DirectLeg(
                    instrument_symbol="BTCUSD", underlying="BTC",
                    instrument_class="PERP", side="BUY", quantity=1,
                    contract_multiplier_e8=100_000, lot_size=1,
                    book=matcher.OrderBook(
                        "BTCUSD",
                        bids=(matcher.BookLevel(99_000_000, 1_000),),
                        asks=(matcher.BookLevel(103_000_000, 1_000),)),
                    mark_micro_usdt=mark),
                margin_required_micro_usdt=10 * MICRO,
                r_contract_micro_usdt=100 * MICRO,
                r_plan_micro_usdt=1 * MICRO,
                stop_price_micro_usdt=99_000_000,
                target_price_micro_usdt=101_000_000)
            result = direct.execute_direct(conn, parent)
            metadata = json.loads(conn.execute(
                "SELECT metadata_json FROM positions WHERE trade_id='slippage-plan'"
            ).fetchone()[0])
            self.assertGreater(metadata["target_price_micro_usdt"],
                               result.fill.fill_price_micro_usdt)
            self.assertLess(metadata["stop_price_micro_usdt"],
                            result.fill.fill_price_micro_usdt)
        finally:
            conn.close()
            raw.cleanup()
