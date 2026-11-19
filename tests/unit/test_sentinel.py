"""Unit tests for the Layer 4 air-gapped risk Sentinel."""
from __future__ import annotations

import sqlite3
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from app import db
from app.domain import sentinel as st

D = Decimal


def candidate(**overrides):
    values = dict(
        candidate_id="cand-1", strategy_id="STRAT-01", underlying="BTC",
        margin_required_atomic=10_000_000,
        delta_candidate=D("0.5"),
        vega_candidate_micro_usdt=1_000_000,
        r_contract_atomic=10_000_000)
    values.update(overrides)
    return st.CandidateSnapshot(**values)


def portfolio(**overrides):
    values = dict(
        equity_start_of_day_atomic=100_000_000,
        current_equity_atomic=100_000_000,
        peak_equity_atomic=100_000_000,
        realized_pnl_atomic=0,
        unrealized_pnl_atomic=0,
        margin_committed_atomic=0,
        wallet_balance_atomic=100_000_000,
        open_positions_count=0,
        open_positions_by_strategy={},
        net_delta_by_underlying={},
        tail_risk_by_underlying={},
        net_vega_micro_usdt=0)
    values.update(overrides)
    return st.PortfolioState(**values)


def oracle(**overrides):
    values = dict(mark_price_micro_usdt=100_000_000,
                  index_price_micro_usdt=100_000_000,
                  age_seconds=D("1"))
    values.update(overrides)
    return st.OracleState(**values)


class GateTests(unittest.TestCase):
    def test_baseline_is_authorized(self):
        decision = st.evaluate(candidate(), portfolio(), oracle())
        self.assertTrue(decision.authorized)
        self.assertIsNone(decision.gate_id)
        self.assertEqual(decision.reason, "AUTHORIZED")

    def test_gate1_exact_five_percent_loss_vetoes(self):
        decision = st.evaluate(
            candidate(), portfolio(realized_pnl_atomic=-5_000_000), oracle())
        self.assertFalse(decision.authorized)
        self.assertEqual(decision.gate_id, "GATE-1")

    def test_gate1_just_inside_limit_passes(self):
        decision = st.evaluate(
            candidate(), portfolio(realized_pnl_atomic=-4_999_999), oracle())
        self.assertTrue(decision.authorized)

    def test_gate2_exact_ten_percent_drawdown_vetoes(self):
        decision = st.evaluate(
            candidate(), portfolio(current_equity_atomic=90_000_000),
            oracle())
        self.assertFalse(decision.authorized)
        self.assertEqual(decision.gate_id, "GATE-2")

    def test_gate3_exact_eighty_percent_margin_vetoes(self):
        decision = st.evaluate(
            candidate(), portfolio(margin_committed_atomic=70_000_000),
            oracle())
        self.assertFalse(decision.authorized)
        self.assertEqual(decision.gate_id, "GATE-3")

    def test_gate4_delta_normalization_uses_contract_multiplier(self):
        self.assertEqual(
            st.normalize_delta(D("0.5"), 1, 100_000), D("0.0005"))
        self.assertEqual(
            st.normalize_delta(D("0.5"), 1, 1_000_000), D("0.005"))
        self.assertEqual(
            st.normalize_delta(D("0.5"), 2, 100_000), D("0.001"))
        self.assertEqual(
            st.normalize_delta(D("0.5"), 1_000, 100_000), D("0.5"))
        for bad in (0, -1, True):
            with self.subTest(bad=bad):
                with self.assertRaises(st.SentinelError):
                    st.normalize_delta(D("0.5"), 1, bad)

    def test_gate4_one_btc_contract_is_far_below_cap(self):
        delta = st.normalize_delta(D("0.50"), 1, 100_000)
        decision = st.evaluate(
            candidate(delta_candidate=delta), portfolio(), oracle())
        self.assertTrue(decision.authorized)
        self.assertLess(abs(delta), D("2.50"))

    def test_gate4_exact_delta_limit_passes_and_above_vetoes(self):
        allowed = st.evaluate(
            candidate(), portfolio(net_delta_by_underlying={"BTC": D("2.0")}),
            oracle())
        self.assertTrue(allowed.authorized)
        blocked = st.evaluate(
            candidate(delta_candidate=D("0.6")),
            portfolio(net_delta_by_underlying={"BTC": D("2.0")}), oracle())
        self.assertFalse(blocked.authorized)
        self.assertEqual(blocked.gate_id, "GATE-4")

    def test_gate5_exact_portfolio_and_strategy_limits_veto(self):
        count = st.evaluate(
            candidate(), portfolio(open_positions_count=20), oracle())
        self.assertEqual(count.gate_id, "GATE-5")
        strategy = st.evaluate(
            candidate(), portfolio(open_positions_by_strategy={"STRAT-01": 4}),
            oracle())
        self.assertEqual(strategy.gate_id, "GATE-5")

    def test_gate6_exact_thirty_five_percent_passes_and_above_vetoes(self):
        allowed = st.evaluate(
            candidate(), portfolio(tail_risk_by_underlying={"BTC": 25_000_000}),
            oracle())
        self.assertTrue(allowed.authorized)
        blocked = st.evaluate(
            candidate(), portfolio(tail_risk_by_underlying={"BTC": 25_000_001}),
            oracle())
        self.assertFalse(blocked.authorized)
        self.assertEqual(blocked.gate_id, "GATE-6")

    def test_gate7_exact_cap_passes_and_above_vetoes(self):
        allowed = st.evaluate(
            candidate(), portfolio(net_vega_micro_usdt=4_000_000), oracle())
        self.assertTrue(allowed.authorized)
        blocked = st.evaluate(
            candidate(), portfolio(net_vega_micro_usdt=4_000_001), oracle())
        self.assertFalse(blocked.authorized)
        self.assertEqual(blocked.gate_id, "GATE-7")

    def test_gate7_unset_cap_vetoes(self):
        decision = st.evaluate(
            candidate(), portfolio(), oracle(),
            st.SentinelConfig(vega_cap_micro_usdt=None))
        self.assertFalse(decision.authorized)
        self.assertEqual(decision.gate_id, "GATE-7")

    def test_oracle_exact_one_percent_and_five_seconds_pass(self):
        allowed = st.evaluate(
            candidate(), portfolio(),
            oracle(mark_price_micro_usdt=101_000_000, age_seconds=D("5")))
        self.assertTrue(allowed.authorized)
        divergence = st.evaluate(
            candidate(), portfolio(),
            oracle(mark_price_micro_usdt=101_000_001))
        self.assertEqual(divergence.gate_id, "ORACLE")
        stale = st.evaluate(
            candidate(), portfolio(), oracle(age_seconds=D("5.0001")))
        self.assertEqual(stale.gate_id, "ORACLE")

    def test_first_violation_wins(self):
        decision = st.evaluate(
            candidate(),
            portfolio(realized_pnl_atomic=-5_000_000,
                      margin_committed_atomic=90_000_000),
            oracle())
        self.assertEqual(decision.gate_id, "GATE-1")


class FailClosedTests(unittest.TestCase):
    def test_none_inputs_fail_closed(self):
        for decision in (
            st.evaluate(None, portfolio(), oracle()),
            st.evaluate(candidate(), None, oracle()),
            st.evaluate(candidate(), portfolio(), None),
        ):
            self.assertFalse(decision.authorized)
            self.assertEqual(decision.gate_id, "SYS")

    def test_missing_or_invalid_fields_fail_closed(self):
        cases = (
            (candidate(), portfolio(wallet_balance_atomic=0), oracle()),
            (candidate(), portfolio(open_positions_by_strategy=None), oracle()),
            (candidate(delta_candidate=D("NaN")), portfolio(), oracle()),
            (candidate(), portfolio(), oracle(mark_price_micro_usdt=None)),
        )
        for args in cases:
            decision = st.evaluate(*args)
            self.assertFalse(decision.authorized)
            self.assertEqual(decision.gate_id, "SYS")

    def test_invalid_config_fails_closed(self):
        decision = st.evaluate(
            candidate(), portfolio(), oracle(),
            st.SentinelConfig(max_positions=0))
        self.assertFalse(decision.authorized)
        self.assertEqual(decision.gate_id, "SYS")


class AuditTests(unittest.TestCase):
    def test_evaluate_and_record_writes_veto_and_approval_rows(self):
        with tempfile.TemporaryDirectory() as raw:
            conn = db.initialise(Path(raw) / "sandwich.db")
            try:
                veto = st.evaluate_and_record(
                    conn, candidate(),
                    portfolio(realized_pnl_atomic=-5_000_000), oracle())
                self.assertFalse(veto.authorized)
                row = conn.execute(
                    "SELECT gate_id, verdict FROM risk_events"
                    " ORDER BY id DESC LIMIT 1").fetchone()
                self.assertEqual(tuple(row), ("GATE-1", "VETO"))
                st.evaluate_and_record(conn, candidate(), portfolio(), oracle())
                row = conn.execute(
                    "SELECT gate_id, verdict FROM risk_events"
                    " ORDER BY id DESC LIMIT 1").fetchone()
                self.assertEqual(tuple(row), ("NONE", "APPROVE"))
                with self.assertRaises(sqlite3.IntegrityError):
                    conn.execute("UPDATE risk_events SET reason='mutated'")
            finally:
                conn.close()


if __name__ == "__main__":
    unittest.main()
