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
class ExitPolicy:
    """Executable exit parameters for one strategy.

    All fractions are of ``R_contract`` (the bounded maximum loss). The stop
    and target are therefore exact integer amounts at entry time and are
    enforced by ``app.engine.position_manager``. The same policy applies to an
    option premium, a perpetual notional or a spot notional; the unit differs,
    the arithmetic does not.
    """

    stop_fraction: Decimal
    target_fraction: Decimal
    trail_arm_fraction: Decimal = Decimal(0)
    trail_distance_fraction: Decimal = Decimal(0)
    trail_enabled: bool = False

    def validate(self) -> None:
        if not (Decimal(0) < self.stop_fraction <= Decimal(1)):
            raise StrategyError("stop fraction must be in (0, 1]")
        if not (Decimal(0) < self.target_fraction):
            raise StrategyError("target fraction must be positive")
        if self.trail_arm_fraction < 0 or self.trail_distance_fraction < 0:
            raise StrategyError("trail parameters must be non-negative")
        if self.trail_enabled and self.trail_distance_fraction <= 0:
            raise StrategyError("enabled trail needs a distance")

    def as_dict(self) -> Dict[str, str]:
        return {
            "stop_fraction": str(self.stop_fraction),
            "target_fraction": str(self.target_fraction),
            "trail_arm_fraction": str(self.trail_arm_fraction),
            "trail_distance_fraction": str(self.trail_distance_fraction),
            "trail_enabled": "1" if self.trail_enabled else "0",
        }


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
    execution_classes: Tuple[str, ...] = ("OPTION",)
    exit_policy: ExitPolicy = field(
        default_factory=lambda: ExitPolicy(Decimal("0.25"), Decimal("0.50")))
    # Assessment-derived entry. Empty tuples mean "trigger only".
    assessment_states: Tuple[str, ...] = ()
    assessment_observations: Tuple[str, ...] = ()
    assessment_min_confidence: int = 0
    requires_direction: bool = False
    purpose: str = ""
    strike_anchor: str = "ATM"
    near_dte_max: Optional[int] = None
    far_dte_min: Optional[int] = None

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
        if not self.execution_classes:
            raise StrategyError("at least one execution class is required")
        if not set(self.execution_classes) <= {"OPTION", "PERP", "SPOT"}:
            raise StrategyError("unknown execution class")
        self.exit_policy.validate()
        if self.assessment_min_confidence < 0 or self.assessment_min_confidence > 100:
            raise StrategyError("assessment confidence must be in 0..100")
        if self.variants and not self.requires_direction:
            raise StrategyError("variant strategies require a direction")
        if self.strike_anchor not in ("ATM", "MAX_OI"):
            raise StrategyError("unknown strike anchor")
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


def exit_amounts(spec: StrategySpec,
                 r_contract_atomic: int) -> Tuple[int, int]:
    """Return ``(stop_loss_atomic, take_profit_atomic)`` for one parent.

    Both are positive integer settlement amounts. They are derived from the
    documented exit fractions and the bounded maximum loss, so the exit engine
    never has to guess a price or a percentage at runtime.
    """
    if not isinstance(r_contract_atomic, int) or r_contract_atomic <= 0:
        raise StrategyError("r_contract_atomic must be a positive integer")
    policy = spec.exit_policy
    stop = int((Decimal(r_contract_atomic) * policy.stop_fraction).to_integral_value(
        rounding="ROUND_HALF_UP"))
    target = int((Decimal(r_contract_atomic) * policy.target_fraction).to_integral_value(
        rounding="ROUND_HALF_UP"))
    return max(1, stop), max(1, target)


def _leg(side: str, option_type: str, offset: int,
         ratio: int = 1, expiry: str = "SAME") -> LegTemplate:
    return LegTemplate(side, option_type, offset, ratio, expiry)


def _spec(strategy_id: str, name: str, family: str, regimes: Tuple[str, ...],
          legs: Tuple[LegTemplate, ...], l_max_kind: str,
          payoff_equation: str, entry: Tuple[str, ...], exit_rules: Tuple[str, ...],
          variants: Optional[Mapping[str, Tuple[LegTemplate, ...]]] = None) -> StrategySpec:
    profile = _profile(strategy_id)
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
        execution_classes=tuple(profile.get("classes", ("OPTION",))),
        exit_policy=ExitPolicy(
            stop_fraction=Decimal(str(profile.get("stop", "0.25"))),
            target_fraction=Decimal(str(profile.get("target", "0.50"))),
            trail_arm_fraction=Decimal(str(profile.get("arm", "0"))),
            trail_distance_fraction=Decimal(str(profile.get("trail", "0"))),
            trail_enabled=bool(profile.get("trail_on", False))),
        assessment_states=tuple(profile.get("states", ())),
        assessment_observations=tuple(profile.get("obs", ())),
        assessment_min_confidence=int(profile.get("confidence", 0)),
        requires_direction=bool(profile.get("direction", False)),
        purpose=str(profile.get("purpose", "")),
        strike_anchor=str(profile.get("anchor", "ATM")),
        near_dte_max=profile.get("near_dte_max"),
        far_dte_min=profile.get("far_dte_min"),
    )


_EQ = "Σ side_i × ratio_i × intrinsic_i(S_T) + net_premium"
_CAL = "near intrinsic(S_T) + far mark at near expiry + net_premium"

# Execution and exit profiles. ``OPTION`` is always the preferred expression;
# ``PERP``/``SPOT`` are fallbacks for strategies whose documented thesis is a
# directional long premium. Credit, condor, fly and calendar theses remain
# option-only because their payoff cannot be reproduced by a linear instrument.
_PROFILES: Dict[str, Dict[str, object]] = {
    "STRAT-01": dict(classes=("OPTION", "PERP", "SPOT"), stop="0.20",
                     target="0.35", arm="0.20", trail="0.10", trail_on=True,
                     states=("BULLISH", "HIGH_VOLATILITY"), obs=("ema_stack", "mtf"),
                     confidence=60, direction=True),
    "STRAT-02": dict(classes=("OPTION", "PERP", "SPOT"), stop="0.20",
                     target="0.40", arm="0.25", trail="0.12", trail_on=True,
                     states=("BEARISH",), obs=("ema_stack", "mtf"),
                     confidence=60, direction=True),
    "STRAT-03": dict(classes=("OPTION",), stop="0.40", target="0.50",
                     states=("BULLISH", "HIGH_VOLATILITY"), obs=("ema_short", "macd"),
                     confidence=55, direction=True),
    "STRAT-04": dict(classes=("OPTION",), stop="0.40", target="0.50",
                     states=("BEARISH",), obs=("ema_short", "macd"),
                     confidence=55, direction=True),
    "STRAT-05": dict(classes=("OPTION",), stop="0.833", target="0.233",
                     states=("RANGE", "NEUTRAL"), obs=(), confidence=0),
    "STRAT-06": dict(classes=("OPTION",), stop="0.833", target="0.233",
                     states=("RANGE", "NEUTRAL"), obs=(), confidence=0),
    "STRAT-07": dict(classes=("OPTION",), stop="0.176", target="0.106",
                     states=("RANGE",), obs=(), confidence=0),
    "STRAT-08": dict(classes=("OPTION",), stop="0.60", target="0.60",
                     states=("RANGE",), obs=(), confidence=0,
                     anchor="MAX_OI"),
    "STRAT-09": dict(classes=("OPTION",), stop="0.18", target="0.30",
                     states=("HIGH_VOLATILITY",), obs=(), confidence=0),
    "STRAT-10": dict(classes=("OPTION",), stop="0.25", target="0.40",
                     states=("HIGH_VOLATILITY",), obs=(), confidence=0),
    "STRAT-11": dict(classes=("OPTION",), stop="1.00", target="0.50",
                     states=("RANGE",), obs=(), confidence=0,
                     anchor="MAX_OI"),
    "STRAT-12": dict(classes=("OPTION", "PERP", "SPOT"), stop="0.20",
                     target="0.35", arm="0.20", trail="0.10", trail_on=True,
                     states=("BULLISH", "HIGH_VOLATILITY"), obs=("vwap", "ema_short"),
                     confidence=50, direction=True),
    "STRAT-13": dict(classes=("OPTION", "PERP", "SPOT"), stop="0.20",
                     target="0.35", arm="0.20", trail="0.10", trail_on=True,
                     states=("BEARISH",), obs=("vwap", "ema_short"),
                     confidence=50, direction=True),
    "STRAT-14": dict(classes=("OPTION",), stop="0.20", target="0.25",
                     states=("RANGE",), obs=(), confidence=0,
                     near_dte_max=2, far_dte_min=7),
    "STRAT-15": dict(classes=("OPTION", "PERP"), stop="0.25", target="0.50",
                     states=("BULLISH", "BEARISH", "HIGH_VOLATILITY"),
                     obs=("breakout",), confidence=55, direction=True,
                     purpose="0DTE directional scalp"),
    "STRAT-16": dict(classes=("OPTION",), stop="0.35", target="0.45",
                     states=("HIGH_VOLATILITY",), obs=(), confidence=0,
                     direction=True),
    "STRAT-17": dict(classes=("OPTION",), stop="0.50", target="0.60",
                     states=("BEARISH",), obs=("breakdown", "volume_expansion"),
                     confidence=55),
    "STRAT-18": dict(classes=("OPTION",), stop="0.50", target="0.60",
                     states=("BULLISH", "HIGH_VOLATILITY"), obs=("breakout", "volume_expansion"),
                     confidence=55),
    "STRAT-19": dict(classes=("OPTION",), stop="0.30", target="0.35",
                     states=("RANGE", "HIGH_VOLATILITY"), obs=(),
                     confidence=0, direction=True),
    "STRAT-20": dict(classes=("OPTION", "PERP"), stop="0.12", target="0.15",
                     states=("BULLISH", "BEARISH", "HIGH_VOLATILITY"), obs=("volume_expansion",),
                     confidence=50, direction=True,
                     purpose="epoch-open directional scalp"),
}


def _profile(strategy_id: str) -> Dict[str, object]:
    return _PROFILES[strategy_id]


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
    "StrategyError", "LegTemplate", "ResolvedStrategy", "ExitPolicy",
    "StrategySpec", "RiskInputs", "RiskBounds", "l_max_atomic", "risk_bounds",
    "exit_amounts", "STRATEGIES", "REGISTRY", "get_strategy",
    "validate_registry",
]
