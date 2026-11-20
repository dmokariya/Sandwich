"""Unit tests for the frozen twenty-strategy contract register."""
from __future__ import annotations

import unittest

from app.domain import strategies as st


class RegistryTests(unittest.TestCase):
    def test_exactly_twenty_canonical_strategies(self) -> None:
        self.assertEqual(len(st.STRATEGIES), 20)
        self.assertEqual(len(st.REGISTRY), 20)
        self.assertEqual(
            [spec.strategy_id for spec in st.STRATEGIES],
            ["STRAT-{0:02d}".format(i) for i in range(1, 21)])

    def test_all_names_and_regimes_are_unique_and_valid(self) -> None:
        names = {spec.name for spec in st.STRATEGIES}
        self.assertEqual(len(names), 20)
        for spec in st.STRATEGIES:
            self.assertTrue(set(spec.eligible_regimes) <= st.ALLOWED_REGIMES)
            self.assertEqual(
                spec.max_hold_minutes, st.FAMILY_HOLD_MINUTES[spec.family])
            self.assertTrue(spec.entry)
            self.assertTrue(spec.exit)
            self.assertTrue(spec.payoff_equation)

    def test_every_strategy_has_a_long_leg_and_no_naked_short(self) -> None:
        for spec in st.STRATEGIES:
            for legs in spec.all_leg_sets():
                self.assertTrue(any(leg.side == "LONG" for leg in legs))
                for option_type in ("CALL", "PUT"):
                    short = sum(leg.ratio for leg in legs
                                if leg.side == "SHORT"
                                and leg.option_type == option_type)
                    long = sum(leg.ratio for leg in legs
                               if leg.side == "LONG"
                               and leg.option_type == option_type)
                    self.assertLessEqual(short, long, spec.strategy_id)

    def test_naked_short_spec_is_rejected(self) -> None:
        spec = st.StrategySpec(
            strategy_id="STRAT-99",
            name="Naked Short",
            family="MOMENTUM",
            eligible_regimes=("REG-01",),
            legs=(st.LegTemplate("SHORT", "CALL", 0),),
            l_max_kind="LONG_PREMIUM",
            max_hold_minutes=240,
            payoff_equation="x",
            entry=("x",), exit=("y",))
        with self.assertRaises(st.StrategyError):
            spec.validate()

    def test_reg01_directional_strategies_accept_high_volatility(self) -> None:
        widened = ("STRAT-01", "STRAT-03", "STRAT-12", "STRAT-15",
                   "STRAT-18", "STRAT-20")
        for strategy_id in widened:
            spec = st.get_strategy(strategy_id)
            self.assertIn("REG-01", spec.eligible_regimes)
            self.assertIn("HIGH_VOLATILITY", spec.assessment_states,
                          strategy_id)
        # The range credit spread is deliberately not widened: high
        # volatility contradicts its thesis.
        self.assertNotIn(
            "HIGH_VOLATILITY",
            st.get_strategy("STRAT-05").assessment_states)

    def test_directional_variants_resolve(self) -> None:
        for strategy_id, expected in (("STRAT-15", "PUT"), ("STRAT-16", "PUT"),
                                      ("STRAT-19", "PUT"), ("STRAT-20", "PUT")):
            resolved = st.get_strategy(strategy_id).resolve("PUT")
            self.assertEqual(resolved.legs[0].option_type, expected)
            self.assertEqual(resolved.direction, "PUT")


class PayoffTests(unittest.TestCase):
    K = 100_000
    W = 1_000

    def test_long_call_payoff(self) -> None:
        resolved = st.get_strategy("STRAT-01").resolve()
        premium = 2_500
        self.assertEqual(
            resolved.payoff(self.K + 3 * self.W, self.K, self.W, -premium),
            3 * self.W - premium)
        self.assertEqual(
            resolved.payoff(self.K - self.W, self.K, self.W, -premium),
            -premium)

    def test_bull_call_debit_spread_payoff(self) -> None:
        resolved = st.get_strategy("STRAT-03").resolve()
        debit = 400
        self.assertEqual(
            resolved.payoff(self.K - self.W, self.K, self.W, -debit), -debit)
        self.assertEqual(
            resolved.payoff(self.K + 3 * self.W, self.K, self.W, -debit),
            self.W - debit)

    def test_credit_spread_payoff_is_bounded(self) -> None:
        resolved = st.get_strategy("STRAT-05").resolve()
        credit = 200
        self.assertEqual(
            resolved.payoff(self.K - 3 * self.W, self.K, self.W, credit),
            credit - self.W)

    def test_iron_condor_payoff_is_bounded(self) -> None:
        resolved = st.get_strategy("STRAT-07").resolve()
        credit = 300
        self.assertEqual(
            resolved.payoff(self.K - 4 * self.W, self.K, self.W, credit),
            credit - 2 * self.W)
        self.assertEqual(
            resolved.payoff(self.K + 4 * self.W, self.K, self.W, credit),
            credit - 2 * self.W)

    def test_broken_wing_butterfly_payoff(self) -> None:
        resolved = st.get_strategy("STRAT-11").resolve()
        credit = 100
        self.assertEqual(
            resolved.payoff(self.K + 4 * self.W, self.K, self.W, credit),
            credit - self.W)

    def test_calendar_requires_far_mark(self) -> None:
        resolved = st.get_strategy("STRAT-14").resolve()
        with self.assertRaises(st.StrategyError):
            resolved.payoff(self.K, self.K, self.W, -100)
        self.assertEqual(
            resolved.payoff(self.K, self.K, self.W, -100, {1: 500}), 400)

    def test_all_twenty_contracts_have_finite_atm_payoff(self) -> None:
        for spec in st.STRATEGIES:
            resolved = spec.resolve("CALL" if spec.variants else None)
            far = {index: 0 for index, leg in enumerate(resolved.legs)
                   if leg.expiry == "FAR"}
            value = resolved.payoff(self.K, self.K, self.W, 0, far)
            self.assertIsInstance(value, int, spec.strategy_id)


class RiskTests(unittest.TestCase):
    def test_lmax_formulas(self) -> None:
        base = st.RiskInputs(
            premium_atomic=1_000, net_debit_atomic=1_000,
            net_credit_atomic=200, width_atomic=1_000,
            friction_atomic=50, planned_stop_atomic=100)
        self.assertEqual(st.l_max_atomic(st.get_strategy("STRAT-01"), base), 1_050)
        self.assertEqual(st.l_max_atomic(st.get_strategy("STRAT-03"), base), 1_050)
        self.assertEqual(st.l_max_atomic(st.get_strategy("STRAT-05"), base), 850)
        self.assertEqual(st.l_max_atomic(st.get_strategy("STRAT-07"), base), 1_850)
        self.assertEqual(st.l_max_atomic(st.get_strategy("STRAT-17"), base), 2_850)

    def test_risk_bounds_enforce_plan_within_contract(self) -> None:
        bounds = st.risk_bounds(st.get_strategy("STRAT-01"), st.RiskInputs(
            premium_atomic=1_000, friction_atomic=50, planned_stop_atomic=100))
        self.assertEqual(bounds.r_contract_atomic, 1_050)
        self.assertEqual(bounds.r_plan_atomic, 150)
        with self.assertRaises(st.StrategyError):
            st.risk_bounds(st.get_strategy("STRAT-01"), st.RiskInputs(
                premium_atomic=1_000, friction_atomic=50,
                planned_stop_atomic=2_000))

    def test_sizing_is_locked_to_one_contract(self) -> None:
        with self.assertRaises(st.StrategyError):
            st.RiskInputs(lots=2).validate()
        with self.assertRaises(st.StrategyError):
            st.RiskInputs(lots=0).validate()

    def test_zero_or_negative_lmax_is_rejected(self) -> None:
        with self.assertRaises(st.StrategyError):
            st.l_max_atomic(st.get_strategy("STRAT-05"), st.RiskInputs(
                width_atomic=100, net_credit_atomic=200))
        with self.assertRaises(st.StrategyError):
            st.l_max_atomic(st.get_strategy("STRAT-01"), st.RiskInputs(
                premium_atomic=0, friction_atomic=0,
                planned_stop_atomic=1))


if __name__ == "__main__":
    unittest.main()
