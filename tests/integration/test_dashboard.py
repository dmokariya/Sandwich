"""Integration tests for the read-only dashboard shell, APIs and SSE stream."""
from __future__ import annotations

import json
import pathlib
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

from app import db, state, web
from app.config import Settings

ROOT = pathlib.Path(__file__).resolve().parents[2]
TEMPLATE = (ROOT / "app" / "templates" / "index.html").read_bytes()


class FakeMarket:
    worker_count = 2

    def chain_snapshot(self):
        return {
            "status": "LIVE",
            "expiry_at": "2026-11-20T08:00:00.000Z",
            "underlying": "BTC",
            "strikes": [{
                "strike": "100000", "call_bid": "10.5", "call_ask": "11",
                "call_bid_size": 4, "call_ask_size": 6,
                "put_bid": "9.5", "put_ask": "10",
                "put_bid_size": 3, "put_ask_size": 2,
            }],
        }


class DashboardTests(unittest.TestCase):
    def setUp(self) -> None:
        self._raw = tempfile.TemporaryDirectory()
        self.tmp = pathlib.Path(self._raw.name)
        self.settings = Settings(
            host="127.0.0.1", port=6262,
            db_path=self.tmp / "sandwich.db",
            manifest_path=ROOT / "protected.manifest.json",
            static_dir=ROOT / "app" / "static",
            backup_dir=self.tmp / "backups", environment={})
        self.conn = db.initialise(self.settings.db_path)
        self.ctx = web.Context(self.conn, self.settings, {"ok": True})
        self.server = ThreadingHTTPServer(
            ("127.0.0.1", 0), web._handler_for(self.ctx, TEMPLATE))
        self.server.daemon_threads = True
        self.thread = threading.Thread(
            target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.server.server_address[1]
        self._opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}))

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.ctx.resources.teardown()
        state.mark_shutdown(self.conn, clean=True)
        self.conn.close()
        self.thread.join(5)
        self._raw.cleanup()

    def get(self, path):
        request = urllib.request.Request(
            "http://127.0.0.1:{0}{1}".format(self.port, path))
        return self._opener.open(request, timeout=5)

    def post_state(self, target):
        request = urllib.request.Request(
            "http://127.0.0.1:{0}/api/state".format(self.port),
            data=json.dumps({"target": target}).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST")
        try:
            with self._opener.open(request, timeout=5) as response:
                return response.status, json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))

    def test_shell_links_local_assets_and_has_strict_csp(self):
        with self.get("/") as response:
            body = response.read()
            csp = response.headers["Content-Security-Policy"]
        self.assertIn(b'<link rel="stylesheet" href="/style.css">', body)
        self.assertIn(b'<link rel="icon" href="/favicon.svg"', body)
        self.assertIn(b'<img src="/logo.svg"', body)
        self.assertIn(b'<script src="/app.js" defer></script>', body)
        self.assertIn(b'id="toast-stack"', body)
        self.assertIn(b'id="telemetry-bar"', body)
        self.assertIn(b'id="tb-diode"', body)
        self.assertNotIn(b"<script>", body)
        self.assertNotIn(b"http://", body)
        self.assertNotIn(b"https://", body)
        self.assertIn("default-src 'self'", csp)
        self.assertIn("script-src 'self'", csp)
        self.assertNotIn("unsafe-inline", csp)

    def test_telemetry_assets_are_native_and_script_free(self):
        with self.get("/app.js") as response:
            script = response.read()
        self.assertIn(b"renderTelemetry", script)
        self.assertIn(b"showToast", script)
        self.assertIn(b"drainEvents", script)
        self.assertNotIn(b"setInterval(", script)
        self.assertNotIn(b"innerHTML", script)

    def test_static_assets_are_served_with_expected_types(self):
        cases = {
            "/style.css": "text/css; charset=utf-8",
            "/app.js": "application/javascript; charset=utf-8",
            "/favicon.svg": "image/svg+xml",
            "/logo.svg": "image/svg+xml",
        }
        for path, content_type in cases.items():
            with self.subTest(path=path):
                with self.get(path) as response:
                    body = response.read()
                    self.assertEqual(response.status, 200)
                    self.assertEqual(response.headers["Content-Type"], content_type)
                    self.assertEqual(response.headers["Cache-Control"], "no-store")
                    self.assertGreater(len(body), 100)

    def test_regime_payload_explains_insufficient_data(self):
        default = self.ctx.latest_regime()
        self.assertEqual(default["status"], "INSUFFICIENT_DATA")
        self.assertEqual(default["diagnostic"]["code"], "NO_BARS")
        self.assertTrue(default["diagnostic"]["action"])

        indicators = {
            "adx": "18.4", "bbw_percentile": "52.0",
            "diagnostic": {
                "code": "NO_MATCH",
                "missing": ["range_definition"],
                "detail": "ADX 18.4 is below 20, but ATR percentile 52 sits "
                          "inside the 35–65 transition band.",
                "action": "Wait for the ATR percentile to leave the band.",
            },
        }
        self.conn.execute(
            "INSERT INTO market_regime_history (instrument_symbol,"
            " candle_open_at, status, regime_id, matched_rule, bars_5m,"
            " indicators_json, evaluated_at) VALUES (?,?,?,?,?,?,?,?)",
            ("BTCUSD", "2026-11-19T12:00:00.000Z", "INSUFFICIENT_DATA",
             None, "G7", 200, json.dumps(indicators),
             "2026-11-19T12:05:00.000Z"))
        live = self.ctx.latest_regime()
        self.assertEqual(live["regime_id"], None)
        self.assertEqual(live["diagnostic"]["code"], "NO_MATCH")
        self.assertIn("35–65", live["diagnostic"]["detail"])

    def test_latest_regime_prefers_the_primary_symbol(self):
        from types import SimpleNamespace
        self.ctx.attach_market(
            SimpleNamespace(primary_symbol="BTCUSD", worker_count=2))
        self.conn.execute(
            "INSERT INTO market_regime_history (instrument_symbol,"
            " candle_open_at, status, regime_id, matched_rule, bars_5m,"
            " indicators_json, evaluated_at) VALUES (?,?,?,?,?,?,?,?)",
            ("BTCUSD", "2026-11-20T08:10:00.000Z", "CLASSIFIED", "REG-03",
             "G7", 2016, json.dumps({"adx": "19.1"}),
             "2026-11-20T08:10:01.000Z"))
        self.conn.execute(
            "INSERT INTO market_regime_history (instrument_symbol,"
            " candle_open_at, status, regime_id, matched_rule, bars_5m,"
            " indicators_json, evaluated_at) VALUES (?,?,?,?,?,?,?,?)",
            ("ZZZUSD", "2026-11-20T08:15:00.000Z", "INSUFFICIENT_DATA",
             None, "G7", 25,
             json.dumps({"diagnostic": {"code": "WARMUP"}}),
             "2026-11-20T08:15:01.000Z"))
        live = self.ctx.latest_regime()
        self.assertEqual(live["instrument_symbol"], "BTCUSD")
        self.assertEqual(live["status"], "CLASSIFIED")
        self.assertEqual(live["regime_id"], "REG-03")

    def test_closed_trade_risk_and_ledger_endpoints(self):
        import datetime as dt
        opened = dt.datetime.now(dt.timezone.utc)
        expiry = (opened + dt.timedelta(hours=6)).strftime(
            "%Y-%m-%dT%H:%M:%S.000Z")
        self.conn.execute(
            "INSERT INTO instruments (instrument_symbol, underlying,"
            " instrument_type, settlement_currency, tick_size_micro_usdt,"
            " strike_price_micro_usdt, lot_size, contract_multiplier,"
            " expiry_at, is_active) VALUES (?,?,?,?,?,?,?,?,?,1)",
            ("C-BTC-100000", "BTC", "CALL", "USDT", 1000, 100_000_000,
             1, 100_000, expiry))
        self.conn.execute(
            "INSERT INTO positions (reference, trade_id, instrument_symbol,"
            " underlying, instrument_type, settlement_currency,"
            " strike_price_micro_usdt, contract_multiplier, lot_size, status,"
            " quantity, entry_price_micro_usdt, opened_at, fees_micro_usdt,"
            " funding_micro_usdt, metadata_json)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            ("p-leg", "t-1", "C-BTC-100000", "BTC", "CALL", "USDT",
             100_000_000, 100_000, 1, "OPEN", 1, 10_000_000,
             opened.strftime("%Y-%m-%dT%H:%M:%S.000Z"), 1_500_000, 0,
             json.dumps({"strategy_id": "STRAT-01", "regime_id": "REG-01",
                         "r_plan_micro_usdt": 5_000_000})))
        self.conn.execute(
            "INSERT INTO score_events (trade_id, strategy_id, regime_id,"
            " outcome, score_delta, net_pnl_micro_usdt, r_multiple_x10000)"
            " VALUES (?,?,?,?,?,?,?)",
            ("t-1", "STRAT-01", "REG-01", "WIN", 10, 2_000_000, 4000))
        self.conn.execute(
            "INSERT INTO risk_events (gate_id, candidate_id, verdict, reason,"
            " cost_model_version) VALUES (?,?,?,?,?)",
            ("GATE-4", "c-1", "VETO", "NET_DELTA_LIMIT", "delta-in-1"))
        self.conn.execute(
            "INSERT INTO system_logs (level, subsystem, message)"
            " VALUES (?,?,?)", ("WARNING", "hydration", "ring short"))
        self.conn.execute(
            "INSERT INTO ledger_entries (entry_type, currency,"
            " amount_micro_usdt, balance_after_micro_usdt, description)"
            " VALUES (?,?,?,?,?)",
            ("PAPER_SEED", "USDT", 10_000_000_000, 10_000_000_000, "seed"))
        self.conn.execute(
            "INSERT INTO funding_rates (instrument_symbol, funding_at,"
            " funding_rate_e8, mark_price_micro_usdt, index_price_micro_usdt)"
            " VALUES (?,?,?,?,?)",
            ("BTCUSD", "2026-11-20T08:00:00.000Z", 8595,
             62_000_000_000, 62_010_000_000))
        self.conn.execute(
            "INSERT OR REPLACE INTO system_config (config_key, config_value)"
            " VALUES ('USDT_INR_REFERENCE_RATE_PAISE', '8875')")
        self.conn.execute(
            "INSERT INTO account_equity_snapshots (account_id, snapshot_date,"
            " cash_micro_usdt, unrealized_pnl_micro_usdt, equity_micro_usdt)"
            " VALUES (?,?,?,?,?)",
            ("PAPER_TRADING_MAIN", "2026-11-18", 10_000_000_000, 0,
             10_000_000_000))
        self.conn.execute(
            "INSERT INTO account_equity_snapshots (account_id, snapshot_date,"
            " cash_micro_usdt, unrealized_pnl_micro_usdt, equity_micro_usdt)"
            " VALUES (?,?,?,?,?)",
            ("PAPER_TRADING_MAIN", "2026-11-19", 10_000_000_000,
             2_000_000, 10_002_000_000))
        self.conn.execute(
            "INSERT INTO tax_reserve_entries (trade_id, currency,"
            " amount_micro_usdt, rate_e8, basis)"
            " VALUES (?,?,?,?,?)",
            ("t-1", "USDT", 20_000, 1_000_000, "gross_positive_settlement"))
        self.conn.execute(
            "INSERT INTO fx_conversions (conversion_id, from_currency,"
            " to_currency, rate_e8, amount_from_micro_usdt, amount_to_paise,"
            " reference) VALUES (?,?,?,?,?,?,?)",
            ("fx-1", "USDT", "INR", 887_500_000, 1_000_000, 8875, "statutory"))

        position = self.ctx.positions()["positions"][0]
        self.assertEqual(position["strategy_id"], "STRAT-01")
        self.assertEqual(position["fees_micro_usdt"], 1_500_000)
        window = position["window"]
        self.assertEqual(window["max_hold_minutes"], 240)
        self.assertEqual(window["exit_rule"], "FAMILY_CAP")
        self.assertGreater(window["seconds_to_exit"], 0)
        self.assertEqual(window["r_plan_micro_usdt"], 5_000_000)

        trade = self.ctx.trades()["trades"][0]
        self.assertEqual(trade["outcome"], "WIN")
        self.assertEqual(trade["r_i"], "0.4")
        self.assertEqual(trade["r_plan_micro_usdt"], 5_000_000)

        risk = self.ctx.risk()
        self.assertEqual(risk["summary"]["VETO"], 1)
        self.assertEqual(risk["events"][0]["gate_id"], "GATE-4")
        self.assertEqual(risk["logs"][0]["subsystem"], "hydration")

        ledger = self.ctx.ledger()
        self.assertEqual(ledger["entries"][0]["description"], "seed")
        self.assertEqual(ledger["funding"][0]["funding_rate_e8"], 8595)

        finance = self.ctx.finance()
        self.assertEqual(finance["reference"]["rate_paise"], 8875)
        self.assertEqual(finance["reference"]["rate_text"], "INR 88.75")
        self.assertEqual(finance["reference"]["source"], "system_config")
        self.assertEqual(len(finance["equity"]), 2)
        self.assertEqual(finance["equity"][1]["equity_micro_usdt"],
                         10_002_000_000)
        self.assertEqual(len(finance["tax_reserve"]), 1)
        self.assertEqual(len(finance["fx_conversions"]), 1)

        for path in ("/api/trades", "/api/risk", "/api/ledger", "/api/finance"):
            with self.get(path) as response:
                self.assertEqual(response.status, 200)
                self.assertIn("json", response.headers["Content-Type"])

    def test_wallet_and_native_inr_position_are_visible(self):
        from app.domain import venues, wallet
        from app.engine import bootstrap
        bootstrap.ensure_account(self.conn)
        wallet.ensure_wallets(self.conn)
        wallet.ensure_inr_allocation(self.conn, venues.DELTA)
        wallet.sync_account_mirror(self.conn, 8_850)
        self.conn.execute(
            "INSERT INTO positions (reference, trade_id, exchange,"
            " instrument_symbol, underlying, instrument_type,"
            " settlement_currency, status, quantity, contract_multiplier,"
            " entry_price_paise, metadata_json)"
            " VALUES ('inr-p','inr-t','DELTA_INDIA','BTC_INR','BTC','SPOT',"
            " 'INR','OPEN',1,10000,640000000,?)",
            (json.dumps({"strategy_id": "STRAT-01", "regime_id": "REG-01"}),))
        position = self.ctx.positions()["positions"][0]
        self.assertTrue(position["native_inr"])
        self.assertEqual(position["entry_price_paise"], 640000000)
        self.assertIsNone(position["entry_price_micro_usdt"])

        payload = self.ctx.dashboard()
        self.assertIn("wallet", payload)
        wallet_payload = payload["wallet"]
        self.assertTrue(any(
            row["exchange"] == venues.DELTA and row["currency"] == "INR"
            and row["holding_units"] == 100_000_000
            for row in wallet_payload["balances"]))
        recon = wallet_payload["reconciliation"]
        for key in ("reconciled", "nav_micro_usdt", "expected_nav_micro_usdt",
                    "nav_difference_micro_usdt", "tds_reserved_micro_usdt",
                    "marks_missing", "duplicate_scores"):
            self.assertIn(key, recon)

    def test_reference_rate_falls_back_when_config_missing(self):
        self.conn.execute(
            "DELETE FROM system_config WHERE config_key = ?",
            ("USDT_INR_REFERENCE_RATE_PAISE",))
        finance = self.ctx.finance()
        self.assertEqual(finance["reference"]["source"], "frozen_fallback")
        self.assertEqual(finance["reference"]["rate_paise"], 8850)

    def test_dashboard_payload_has_snapshot_buckets_positions_and_chain(self):
        self.ctx.attach_market(FakeMarket())
        with self.get("/api/dashboard") as response:
            payload = json.loads(response.read().decode("utf-8"))
        self.assertEqual(payload["snapshot"]["state"]["app_power_state"], "POWER_OFF")
        self.assertEqual(payload["snapshot"]["state"]["workers"], 2)
        self.assertEqual(len(payload["buckets"]), 120)
        self.assertEqual(payload["positions"], [])
        self.assertEqual(payload["chain"]["status"], "LIVE")
        self.assertEqual(payload["chain"]["strikes"][0]["call_bid"], "10.5")
        self.assertIn("telemetry", payload)
        self.assertEqual(payload["telemetry"]["feed"]["status"], "OFFLINE")
        self.assertEqual(payload["telemetry"]["events"], [])
        self.assertIn("subscriptions",
                      payload["telemetry"]["feed"])
        self.assertEqual(
            payload["telemetry"]["feed"]["subscriptions"]["l2_symbols"], 0)

    def test_telemetry_status_is_read_only_and_exact(self):
        from app.engine import bootstrap

        bootstrap.ensure_account(self.conn)
        before = tuple(self.conn.execute(
            "SELECT balance_micro_usdt, updated_at FROM account_balances"
            " WHERE account_id = 'PAPER_TRADING_MAIN' AND currency = 'USDT'"
        ).fetchone())
        with self.get("/api/telemetry/status") as response:
            payload = json.loads(response.read().decode("utf-8"))
        after = tuple(self.conn.execute(
            "SELECT balance_micro_usdt, updated_at FROM account_balances"
            " WHERE account_id = 'PAPER_TRADING_MAIN' AND currency = 'USDT'"
        ).fetchone())
        self.assertEqual(before, after)
        self.assertEqual(payload["engine"]["paper_balance_micro_usdt"],
                         10_000_000_000)
        self.assertEqual(payload["engine"]["paper_balance_text"], "10000")
        self.assertEqual(payload["caps"]["daily_limit"], 50)
        self.assertEqual(payload["caps"]["vega_cap_text"], "5.0")
        self.assertEqual(payload["ring"]["capacity"], 2016)
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM orders").fetchone()[0], 0)

    def test_micro_usdt_formatting_never_uses_floats(self):
        self.assertEqual(web.format_micro_usdt(10_000_000_000), "10000")
        self.assertEqual(web.format_micro_usdt(10_500_000), "10.5")
        self.assertEqual(web.format_micro_usdt(1), "0.000001")
        self.assertEqual(web.format_micro_usdt(-5_000_000), "-5")
        self.assertIsNone(web.format_micro_usdt(None))

    def test_chain_without_market_provider_reports_no_live_feed(self):
        with self.get("/api/chain") as response:
            payload = json.loads(response.read().decode("utf-8"))
        self.assertEqual(payload["status"], "NO_LIVE_FEED")
        self.assertEqual(payload["strikes"], [])

    def test_telemetry_is_one_shot_in_power_off(self):
        with self.get("/api/telemetry") as response:
            body = response.read().decode("utf-8")
        self.assertIn("event: dashboard", body)
        self.assertIn("event: close", body)
        self.assertIn("POWER_OFF", body)

    def test_telemetry_pushes_state_change_then_closes(self):
        self.assertEqual(self.post_state("POWER_ON")[0], 200)
        response = self.get("/api/telemetry")
        buffer = b""
        while b"\n\n" not in buffer:
            chunk = response.read(1)
            if not chunk:
                self.fail("stream ended before the first dashboard event")
            buffer += chunk
        self.assertIn(b"event: dashboard", buffer)
        self.assertEqual(self.post_state("POWER_OFF")[0], 200)
        rest = response.read().decode("utf-8")
        response.close()
        self.assertIn("event: dashboard", rest)
        self.assertIn("event: close", rest)
        self.assertIn("POWER_OFF", rest)

    def test_cross_origin_dashboard_control_is_refused(self):
        request = urllib.request.Request(
            "http://127.0.0.1:{0}/api/state".format(self.port),
            data=json.dumps({"target": "POWER_ON"}).encode("utf-8"),
            headers={"Content-Type": "application/json",
                     "Origin": "https://example.invalid"},
            method="POST")
        try:
            with self._opener.open(request, timeout=5) as response:
                self.fail("cross-origin control must be refused")
        except urllib.error.HTTPError as exc:
            self.assertEqual(exc.code, 403)
            self.assertIn("loopback", exc.read().decode("utf-8"))
        self.assertIs(state.load(self.conn), state.Power.POWER_OFF)

    def test_lifecycle_hook_follows_every_transition(self):
        calls = []
        self.ctx.attach_lifecycle(lambda power: calls.append(power))
        for target in ("POWER_ON", "AUTOTRADER_RUNNING", "TAKE_BREAK",
                       "POWER_ON", "POWER_OFF"):
            status, body = self.post_state(target)
            self.assertEqual(status, 200)
            self.assertTrue(body.get("lifecycle_ok"), body)
        self.assertEqual([power.value for power in calls],
                         ["AUTOTRADER_RUNNING", "AUTOTRADER_RUNNING",
                          "TAKE_BREAK", "AUTOTRADER_RUNNING", "POWER_OFF"])

    def test_dashboard_refuses_invalid_target_and_illegal_edge(self):
        status, body = self.post_state("BOGUS")
        self.assertEqual(status, 400)
        self.assertEqual(body["error"], "bad_request")
        status, body = self.post_state("AUTOTRADER_RUNNING")
        self.assertEqual(status, 409)
        self.assertEqual(body["error"], "transition_refused")

    def test_logs_api_filters_and_reports_metadata(self):
        self.ctx.log.warning("feed", "ticker refresh failed",
                             {"symbol": "BTCUSD"})
        self.ctx.log.info("boot", "Sandwich booted")
        with self.get("/api/logs?level=WARNING&subsystem=feed") as response:
            payload = json.loads(response.read().decode("utf-8"))
        self.assertEqual(payload["returned"], 1)
        entry = payload["logs"][0]
        self.assertEqual(entry["subsystem"], "feed")
        self.assertEqual(entry["metadata"]["symbol"], "BTCUSD")
        self.assertEqual(payload["filters"]["level"], "WARNING")

    def test_logs_api_clamps_limit(self):
        self.ctx.log.info("boot", "Sandwich booted")
        with self.get("/api/logs?limit=not-a-number") as response:
            payload = json.loads(response.read().decode("utf-8"))
        self.assertEqual(payload["limit"], 200)
        with self.get("/api/logs?limit=99999") as response:
            payload = json.loads(response.read().decode("utf-8"))
        self.assertEqual(payload["limit"], 1000)


if __name__ == "__main__":
    unittest.main()
