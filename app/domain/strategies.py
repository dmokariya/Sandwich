"""Frozen twenty-strategy contract register for BTC/ETH options.

This module is a pure domain specification. It does not evaluate live signals,
place orders or run a matching engine. It defines:

* leg topology relative to an ATM reference strike;
* the expiry payoff function;
* the bounded worst-case ``L_max`` formula;
* ``R_plan`` / ``R_contract`` validation;
* eligible regimes and maximum holding horizon.

Source of truth: ``ARCHITECTURE.md`` §11 (20-contract register).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Dict, Iterable, Mapping, Optional, Sequence, Tuple

MAX_LOTS = 1
ALLOWED_REGIMES = frozenset({
    "REG-01", "REG-02", "REG-03", "REG-04", "REG-05", "REG-06",
})
FAMILY_HOLD_MINUTES = {
    "SCALP": 30,
    "MOMENTUM": 4 * 60,
    "DIRECTIONAL_SPREAD": 8 * 60,
    "RANGE_THETA": 12 * 60,
    "VOL_EVENT": 4 * 60,
    "CALENDAR": 72 * 60,
}
LMAX_KINDS = frozenset({
    "LONG_PREMIUM", "DEBIT", "CREDIT_WIDTH", "CREDIT_CONDOR",
    "CREDIT_RATIO",
})
SIDES = frozenset({"LONG", "SHORT"})
OPTION_TYPES = frozenset({"CALL", "PUT"})


class StrategyError(ValueError):
    """Invalid strategy construction, topology or risk bound."""


@dataclass(frozen=True)
class LegTemplate:
    side: str
    option_type: str
    strike_offset_w: int
    ratio: int = 1
    expiry: str = "SAME"  # SAME, NEAR, FAR

    def validate(self) -> None:
        if self.side not in SIDES:
            raise StrategyError("leg side must be LONG or SHORT")
        if self.option_type not in OPTION_TYPES:
            raise StrategyError("leg option_type must be CALL or PUT")
        if self.expiry not in ("SAME", "NEAR", "FAR"):
            raise StrategyError("leg expiry must be SAME, NEAR or FAR")
        if self.ratio < 1:
            raise StrategyError("leg ratio must be >= 1")


@dataclass(frozen=True)
class ResolvedStrategy:
    spec: "StrategySpec"
    legs: Tuple[LegTemplate, ...]
    direction: Optional[str]

    @property
    def strategy_id(self) -> str:
        return self.spec.strategy_id

    def payoff(self, underlying_price: int, strike_ref: int, width: int,
               net_premium: int,
               far_values: Optional[Mapping[int, int]] = None) -> int:
        """Integer expiry payoff; far legs require a mark in ``far_values``."""
        total = int(net_premium)
        for index, leg in enumerate(self.legs):
            strike = strike_ref + leg.strike_offset_w * width
            if leg.expiry == "FAR":
                if far_values is None or index not in far_values:
                    raise StrategyError("calendar far leg requires far_values")
                value = int(far_values[index])
            elif leg.option_type == "CALL":
                value = max(0, underlying_price - strike)
            else:
                value = max(0, strike - underlying_price)
            sign = 1 if leg.side == "LONG" else -1
            total += sign * leg.ratio * value
        return total


@dataclass(frozen=True)
class StrategySpec:
    strategy_id: str
    name: str
    family: str
    eligible_regimes: Tuple[str, ...]
    legs: Tuple[LegTemplate, ...]
    l_max_kind: str
    max_hold_minutes: int
    payoff_equation: str
    entry: Tuple[str, ...]
    exit: Tuple[str, ...]
    variants: Mapping[str, Tuple[LegTemplate, ...]] = field(default_factory=dict)

    def all_leg_sets(self) -> Tuple[Tuple[LegTemplate, ...], ...]:
        if self.variants:
            return tuple(self.variants.values())
        return (self.legs,)

    def resolve(self, direction: Optional[str] = None) -> ResolvedStrategy:
        if self.variants:
            key = (direction or "CALL").upper()
            if key not in self.variants:
                raise StrategyError("unknown direction {0!r}".format(direction))
            legs = self.variants[key]
        else:
            key = None
            legs = self.legs
        return ResolvedStrategy(self, legs, key)

    def validate(self) -> None:
        if not self.strategy_id.startswith("STRAT-"):
            raise StrategyError("invalid strategy id")
        if self.family not in FAMILY_HOLD_MINUTES:
            raise StrategyError("unknown strategy family")
        if self.max_hold_minutes != FAMILY_HOLD_MINUTES[self.family]:
            raise StrategyError("holding horizon does not match family")
        if not self.eligible_regimes or not set(self.eligible_regimes) <= ALLOWED_REGIMES:
            raise StrategyError("invalid regime eligibility")
        if self.l_max_kind not in LMAX_KINDS:
            raise StrategyError("unknown L_max kind")
        if not self.payoff_equation:
            raise StrategyError("payoff equation is required")
        if not self.entry or not self.exit:
            raise StrategyError("entry and exit rules are required")
        for legs in self.all_leg_sets():
            if not legs:
                raise StrategyError("strategy needs at least one leg")
            if not any(leg.side == "LONG" for leg in legs):
                raise StrategyError("strategy needs at least one long leg")
            for leg in legs:
                leg.validate()
            for option_type in OPTION_TYPES:
                short = sum(leg.ratio for leg in legs
                            if leg.side == "SHORT" and leg.option_type == option_type)
                long = sum(leg.ratio for leg in legs
                           if leg.side == "LONG" and leg.option_type == option_type)
                if short > long:
                    raise StrategyError(
                        "unbounded short {0} leg".format(option_type))
            expiries = {leg.expiry for leg in legs}
            if "FAR" in expiries and "NEAR" not in expiries:
                raise StrategyError("far leg requires a near leg")


@dataclass(frozen=True)
class RiskInputs:
    """All monetary values are integer settlement atomic units."""

    premium_atomic: int = 0
    net_debit_atomic: int = 0
    net_credit_atomic: int = 0
    width_atomic: int = 0
    friction_atomic: int = 0
    planned_stop_atomic: int = 0
    lots: int = 1

    def validate(self) -> None:
        values = (self.premium_atomic, self.net_debit_atomic,
                  self.net_credit_atomic, self.width_atomic,
                  self.friction_atomic, self.planned_stop_atomic)
        if any(value < 0 for value in values):
            raise StrategyError("risk inputs must be non-negative integers")
        if self.lots < 1 or self.lots > MAX_LOTS:
            raise StrategyError("sizing is locked to one baseline contract")
        if self.planned_stop_atomic <= 0:
            raise StrategyError("planned stop must be positive")


@dataclass(frozen=True)
class RiskBounds:
    l_max_atomic: int
    r_contract_atomic: int
    r_plan_atomic: int


def l_max_atomic(spec: StrategySpec, inputs: RiskInputs) -> int:
    inputs.validate()
    lots = inputs.lots
    if spec.l_max_kind == "LONG_PREMIUM":
        value = inputs.premium_atomic + inputs.friction_atomic
    elif spec.l_max_kind == "DEBIT":
        value = inputs.net_debit_atomic + inputs.friction_atomic
    elif spec.l_max_kind == "CREDIT_WIDTH":
        value = inputs.width_atomic * lots - inputs.net_credit_atomic + inputs.friction_atomic
    elif spec.l_max_kind == "CREDIT_CONDOR":
        value = (2 * inputs.width_atomic * lots
                 - inputs.net_credit_atomic + inputs.friction_atomic)
    elif spec.l_max_kind == "CREDIT_RATIO":
        value = (3 * inputs.width_atomic * lots
                 - inputs.net_credit_atomic + inputs.friction_atomic)
    else:
        raise StrategyError("unknown L_max kind")
    if value <= 0:
        raise StrategyError("L_max must be finite and positive")
    return int(value)


def risk_bounds(spec: StrategySpec, inputs: RiskInputs) -> RiskBounds:
    bounds = RiskBounds(
        l_max_atomic=l_max_atomic(spec, inputs),
        r_contract_atomic=l_max_atomic(spec, inputs) * inputs.lots,
        r_plan_atomic=inputs.planned_stop_atomic + inputs.friction_atomic,
    )
    if not (0 < bounds.r_plan_atomic <= bounds.r_contract_atomic):
        raise StrategyError(
            "must satisfy 0 < R_plan <= R_contract < infinity")
    return bounds


def _leg(side: str, option_type: str, offset: int,
         ratio: int = 1, expiry: str = "SAME") -> LegTemplate:
    return LegTemplate(side, option_type, offset, ratio, expiry)


def _spec(strategy_id: str, name: str, family: str, regimes: Tuple[str, ...],
          legs: Tuple[LegTemplate, ...], l_max_kind: str,
          payoff_equation: str, entry: Tuple[str, ...], exit_rules: Tuple[str, ...],
          variants: Optional[Mapping[str, Tuple[LegTemplate, ...]]] = None) -> StrategySpec:
    return StrategySpec(
        strategy_id=strategy_id,
        name=name,
        family=family,
        eligible_regimes=regimes,
        legs=legs,
        l_max_kind=l_max_kind,
        max_hold_minutes=FAMILY_HOLD_MINUTES[family],
        payoff_equation=payoff_equation,
        entry=entry,
        exit=exit_rules,
        variants=variants or {},
    )


_EQ = "Σ side_i × ratio_i × intrinsic_i(S_T) + net_premium"
_CAL = "near intrinsic(S_T) + far mark at near expiry + net_premium"

STRATEGIES: Tuple[StrategySpec, ...] = (
    _spec("STRAT-01", "Bull Momentum Long Call", "MOMENTUM", ("REG-01", "REG-05"),
          (_leg("LONG", "CALL", 0),), "LONG_PREMIUM", _EQ,
          ("REG-01/05", "Close>EMA9>EMA20", "Supertrend bull",
           "Volume>1.5xSMA20", "RSI14 60-75"),
          ("SL -20% or swing low", "TP +35%", "Trail +20%",
           "Exit below EMA20 or RSI14>80")),
    _spec("STRAT-02", "Bear Momentum Long Put", "MOMENTUM", ("REG-02", "REG-05"),
          (_leg("LONG", "PUT", 0),), "LONG_PREMIUM", _EQ,
          ("REG-02/05", "Close<EMA9<EMA20", "Supertrend bear",
           "Volume>1.5xSMA20", "RSI14 25-40"),
          ("SL -20% or swing high", "TP +40%", "Trail +25%",
           "Exit above EMA20 or RSI14<20")),
    _spec("STRAT-03", "Bull Call Debit Spread", "DIRECTIONAL_SPREAD", ("REG-01", "REG-05"),
          (_leg("LONG", "CALL", 0), _leg("SHORT", "CALL", 1)),
          "DEBIT", _EQ,
          ("REG-01/05", "Close>EMA20>EMA50", "MACD>signal",
           "Net debit<=45% width"),
          ("TP 50% of max profit", "SL 40% of debit", "MACD bear cross 15m")),
    _spec("STRAT-04", "Bear Put Debit Spread", "DIRECTIONAL_SPREAD", ("REG-02", "REG-05"),
          (_leg("LONG", "PUT", 0), _leg("SHORT", "PUT", -1)),
          "DEBIT", _EQ,
          ("REG-02/05", "Close<EMA20<EMA50", "MACD<signal",
           "Net debit<=45% width"),
          ("TP 50% of max profit", "SL 40% of debit", "MACD bull cross 15m")),
    _spec("STRAT-05", "Bull Put Credit Spread", "DIRECTIONAL_SPREAD", ("REG-01", "REG-03"),
          (_leg("SHORT", "PUT", -1), _leg("LONG", "PUT", -2)),
          "CREDIT_WIDTH", _EQ,
          ("REG-01/03", "Bounce S1/lower BB", "RSI14 45->50",
           "Credit>=25% width"),
          ("Capture 70% credit", "SL spread value 2.5x credit",
           "Exit below short strike")),
    _spec("STRAT-06", "Bear Call Credit Spread", "DIRECTIONAL_SPREAD", ("REG-02", "REG-03"),
          (_leg("SHORT", "CALL", 1), _leg("LONG", "CALL", 2)),
          "CREDIT_WIDTH", _EQ,
          ("REG-02/03", "Reject R1/upper BB", "RSI14 turns down from >55",
           "Credit>=25% width"),
          ("Capture 70% credit", "SL spread value 2.5x credit",
           "Exit above short strike")),
    _spec("STRAT-07", "Market Neutral Iron Condor", "RANGE_THETA", ("REG-03", "REG-06"),
          (_leg("SHORT", "PUT", -1), _leg("LONG", "PUT", -3),
           _leg("SHORT", "CALL", 1), _leg("LONG", "CALL", 3)),
          "CREDIT_CONDOR", _EQ,
          ("REG-03/06", "15m ADX14<18", "Range<1% for 6h",
           "Credit>=30% wing width"),
          ("Capture 60% credit", "SL 100% credit", "Short-strike breach")),
    _spec("STRAT-08", "Pinned ATM Iron Butterfly", "RANGE_THETA", ("REG-03", "REG-06"),
          (_leg("SHORT", "CALL", 0), _leg("SHORT", "PUT", 0),
           _leg("LONG", "CALL", 1), _leg("LONG", "PUT", -1)),
          "CREDIT_WIDTH", _EQ,
          ("REG-03/06", "Spot within 0.15% max OI strike", "ADX14<15",
           "Credit>=60% wing width"),
          ("+40% credit", "SL -40% credit", "Drift >0.5% from center")),
    _spec("STRAT-09", "Long Straddle Volatility Breakout", "VOL_EVENT", ("REG-05",),
          (_leg("LONG", "CALL", 0), _leg("LONG", "PUT", 0)),
          "LONG_PREMIUM", _EQ,
          ("REG-05", "BBW lowest 10% prior 3h",
           "5m close outside BB", "Volume>2xSMA20"),
          ("TP +30% premium", "SL -18%", "90-minute time stop")),
    _spec("STRAT-10", "Long Strangle Volatility Breakout", "VOL_EVENT", ("REG-05",),
          (_leg("LONG", "CALL", 1), _leg("LONG", "PUT", -1)),
          "LONG_PREMIUM", _EQ,
          ("REG-05", "7d RV>85th percentile",
           "Break 1-day high/low", "Expanding ATR"),
          ("TP +40% premium", "SL -25%", "2-hour stall")),
    _spec("STRAT-11", "Broken-Wing Butterfly (Skewed Call Fly)", "RANGE_THETA",
          ("REG-03", "REG-06"),
          (_leg("LONG", "CALL", 0), _leg("SHORT", "CALL", 1, 2),
           _leg("LONG", "CALL", 3)),
          "CREDIT_WIDTH", _EQ,
          ("REG-03/06", "Spot within 0.25% K2", "BBW<BBW_p20",
           "ADX14<25", "Net credit>=0", "L_max<=2% equity"),
          ("TP 60% max profit", "Structural L_max stop",
           "Reject if L_max<=0")),
    _spec("STRAT-12", "Epoch VWAP Pullback Long Call", "MOMENTUM", ("REG-01",),
          (_leg("LONG", "CALL", 1),), "LONG_PREMIUM", _EQ,
          ("REG-01", "Above epoch VWAP", "Pullback to VWAP +/-0.1%",
           "Bullish reversal candle", "RSI14>=45"),
          ("SL -20% or VWAP break", "TP +35%", "Swing-high rejection")),
    _spec("STRAT-13", "Epoch VWAP Rejection Long Put", "MOMENTUM", ("REG-02",),
          (_leg("LONG", "PUT", 0),), "LONG_PREMIUM", _EQ,
          ("REG-02", "Below epoch VWAP", "Rally to VWAP +/-0.1%",
           "Bearish reversal candle", "RSI14<=55"),
          ("SL -20% or VWAP break", "TP +35%", "Swing-low rejection")),
    _spec("STRAT-14", "Diagonal / Calendar Spread", "CALENDAR", ("REG-03",),
          (_leg("SHORT", "CALL", 0, 1, "NEAR"),
           _leg("LONG", "CALL", 0, 1, "FAR")),
          "DEBIT", _CAL,
          ("REG-03", "Near DTE<=2", "Far DTE>=7",
           "Spot within 0.25% strike", "Near IV>=far IV"),
          ("TP +25% debit", "SL -20%", "Close before near expiry")),
    _spec("STRAT-15", "Expiry-Day 0DTE Gamma Scalp", "SCALP",
          ("REG-01", "REG-02", "REG-05"),
          (_leg("LONG", "CALL", 0),), "LONG_PREMIUM", _EQ,
          ("Expiry day", "Configured pre-settlement window",
           "REG-01/02/05", "Range breakout", "Volume spike"),
          ("TP +50%", "SL -25%", "25-minute hard stop",
           "Trail to breakeven at +25%"),
          variants={
              "CALL": (_leg("LONG", "CALL", 0),),
              "PUT": (_leg("LONG", "PUT", 0),),
          }),
    _spec("STRAT-16", "Bollinger Squeeze Breakout Debit Spread",
          "DIRECTIONAL_SPREAD", ("REG-05",),
          (_leg("LONG", "CALL", 1), _leg("SHORT", "CALL", 3)),
          "DEBIT", _EQ,
          ("REG-05", "Bands inside Keltner 12 periods",
           "15m close outside band", "Expanding bandwidth"),
          ("TP +45% max profit", "SL -35% debit", "Re-enter bands"),
          variants={
              "CALL": (_leg("LONG", "CALL", 1), _leg("SHORT", "CALL", 3)),
              "PUT": (_leg("LONG", "PUT", -1), _leg("SHORT", "PUT", -3)),
          }),
    _spec("STRAT-17", "Ratio Put Backspread", "DIRECTIONAL_SPREAD",
          ("REG-02", "REG-05"),
          (_leg("SHORT", "PUT", 0), _leg("LONG", "PUT", -3, 2)),
          "CREDIT_RATIO", _EQ,
          ("REG-02/05", "7d RV>80th percentile", "Break 3-day support",
           "Net credit or debit<0.1W"),
          ("TP +60% ROI", "SL above short strike / 1% adverse",
           "Exit on IV collapse")),
    _spec("STRAT-18", "Ratio Call Backspread", "DIRECTIONAL_SPREAD",
          ("REG-01", "REG-05"),
          (_leg("SHORT", "CALL", 0), _leg("LONG", "CALL", 3, 2)),
          "CREDIT_RATIO", _EQ,
          ("REG-01/05", "Break 3-day resistance", "Volume>2xSMA20",
           "Net credit or near-zero debit"),
          ("TP +60% ROI", "SL below short strike / 1% reversal",
           "Exit on RSI14>85")),
    _spec("STRAT-19", "Extreme Band Reversion Butterfly", "RANGE_THETA", ("REG-04",),
          (_leg("LONG", "CALL", -1), _leg("SHORT", "CALL", 0, 2),
           _leg("LONG", "CALL", 1)),
          "DEBIT", _EQ,
          ("REG-04", "Wick outside 2.5sigma", "Close back inside 2.0sigma",
           "RSI divergence"),
          ("TP SMA20 or +35%", "SL -30% planned risk"),
          variants={
              "CALL": (_leg("LONG", "CALL", -1), _leg("SHORT", "CALL", 0, 2),
                       _leg("LONG", "CALL", 1)),
              "PUT": (_leg("LONG", "PUT", 1), _leg("SHORT", "PUT", 0, 2),
                      _leg("LONG", "PUT", -1)),
          }),
    _spec("STRAT-20", "Epoch-Open Multi-Tranche Scalp", "SCALP",
          ("REG-01", "REG-02"),
          (_leg("LONG", "CALL", 0),), "LONG_PREMIUM", _EQ,
          ("00:00-00:30 UTC", "REG-01/02", "1m Supertrend flip",
           "Tick surge>3x baseline", "High-volume 1m confirmation"),
          ("50% at +15%", "50% Chandelier 2xATR14",
           "Hard stop -12%"),
          variants={
              "CALL": (_leg("LONG", "CALL", 0),),
              "PUT": (_leg("LONG", "PUT", 0),),
          }),
)

REGISTRY: Dict[str, StrategySpec] = {spec.strategy_id: spec for spec in STRATEGIES}


def get_strategy(strategy_id: str) -> StrategySpec:
    try:
        return REGISTRY[strategy_id]
    except KeyError as exc:
        raise StrategyError("unregistered strategy {0!r}".format(strategy_id)) from exc


def validate_registry() -> None:
    if len(STRATEGIES) != 20:
        raise StrategyError("exactly 20 strategies are required")
    if len(REGISTRY) != 20:
        raise StrategyError("strategy ids must be unique")
    if len({spec.name for spec in STRATEGIES}) != 20:
        raise StrategyError("strategy names must be unique")
    for index, spec in enumerate(STRATEGIES, 1):
        if spec.strategy_id != "STRAT-{0:02d}".format(index):
            raise StrategyError("strategy ids must be STRAT-01..STRAT-20")
        spec.validate()


validate_registry()

__all__ = [
    "MAX_LOTS", "ALLOWED_REGIMES", "FAMILY_HOLD_MINUTES", "LMAX_KINDS",
    "StrategyError", "LegTemplate", "ResolvedStrategy", "StrategySpec",
    "RiskInputs", "RiskBounds", "l_max_atomic", "risk_bounds",
    "STRATEGIES", "REGISTRY", "get_strategy", "validate_registry",
]
