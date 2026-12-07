"""Parameter objects.

Everything that could be tuned lives here so that the set of choices made is
visible in one place.  The README is explicit that tuning to improve the equity
curve is the failure mode this project exists to expose, so these defaults are
fixed up front and the sweep in ``backtest.py`` reports *all* variants rather
than selecting among them.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Literal, Optional

Weighting = Literal["equal", "invvol"]
SignalPrice = Literal["close", "hl2"]
Normalization = Literal["rank", "zscore"]
DelistPolicy = Literal["carry_forward", "minus_100"]


# ---------------------------------------------------------------------------
# Costs
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class CostParams:
    """Per-universe transaction and financing costs.

    Spread and borrow are the two components the competition platform almost
    certainly does not charge.  The gap they open between live P&L and the
    cost-adjusted backtest is the central measurement of this project.
    """

    # Commission, charged per share on every share traded, each way.
    commission_per_share: float = 0.005

    # Half-spread paid on entry and again on exit, in basis points of notional.
    # This is the *floor*; costs.scale_half_spread widens it per name with
    # Amihud illiquidity, up to half_spread_cap_bps on the universe spec.
    half_spread_bps: float = 5.0

    # Square-root market impact:
    #     impact_bps = impact_coef * sqrt(order_shares / ADV_shares) * sigma_daily_bps
    # impact_coef ~ 0.5 with sigma expressed as a *daily* volatility is the
    # standard calibration (Almgren, Thum, Hauptmann & Li 2005, "Direct
    # estimation of equity market impact"; Torre & Ferrari 1997, BARRA MI).
    impact_coef: float = 0.5

    # --- Endogenous short borrow -------------------------------------------
    # annual_rate = clip(base * exp(ret_beta * up_move_5d / 10%
    #                               + size_beta * (1 - size_percentile)),
    #                    floor, cap)
    # Borrow must increase in recent return and decrease in size: the short leg
    # shorts names that have just spiked, which is exactly when they go hard to
    # borrow.  Demonstrating that correlation with the signal is the point;
    # the precision of the level is not.
    borrow_base_annual: float = 0.005
    borrow_ret_beta: float = 0.0
    borrow_size_beta: float = 0.0
    borrow_floor_annual: float = 0.0025
    borrow_cap_annual: float = 0.05

    # Master switch for the costs-ON / costs-OFF comparison.
    enabled: bool = True

    def off(self) -> "CostParams":
        """Costs-OFF twin of this parameter set (the competition platform)."""
        return replace(self, enabled=False)


# Universe A: large, liquid, tight spreads, general-collateral borrow.
COSTS_LIQUID = CostParams(
    half_spread_bps=5.0,
    borrow_base_annual=0.005,
    borrow_ret_beta=0.35,
    borrow_size_beta=0.60,
    borrow_floor_annual=0.0025,
    borrow_cap_annual=0.05,
)

# Universe B: small, wide, frequently special.  README gives a 50-150 bps
# half-spread range and 10-100% borrow.  The spread floor is 50 bps and is
# scaled per name by Amihud illiquidity up to the 150 bps cap.
COSTS_ILLIQUID = CostParams(
    half_spread_bps=50.0,
    borrow_base_annual=0.10,
    borrow_ret_beta=0.50,
    borrow_size_beta=0.80,
    borrow_floor_annual=0.10,
    borrow_cap_annual=1.00,
)


# ---------------------------------------------------------------------------
# Universes
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class UniverseSpec:
    name: str
    label: str
    cap_rank_lo: int
    cap_rank_hi: int
    min_price: float
    min_dollar_volume: float
    max_dollar_volume: Optional[float]
    costs: CostParams
    half_spread_cap_bps: float
    # S&P 500 membership is reconstructed point-in-time for Universe A; the
    # illiquid universe is ranked by market cap at each rebalance instead.
    use_sp500_membership: bool = False


UNIVERSE_A = UniverseSpec(
    name="A",
    label="Liquid (S&P 500 / top 500 by market cap)",
    cap_rank_lo=1,
    cap_rank_hi=500,
    min_price=5.0,
    min_dollar_volume=10_000_000.0,
    max_dollar_volume=None,
    costs=COSTS_LIQUID,
    half_spread_cap_bps=15.0,
    use_sp500_membership=True,
)

UNIVERSE_B = UniverseSpec(
    name="B",
    label="Illiquid (market-cap rank 1000-3000)",
    cap_rank_lo=1000,
    cap_rank_hi=3000,
    min_price=1.0,
    min_dollar_volume=100_000.0,
    max_dollar_volume=5_000_000.0,
    costs=COSTS_ILLIQUID,
    half_spread_cap_bps=150.0,
    use_sp500_membership=False,
)

UNIVERSES = {"A": UNIVERSE_A, "B": UNIVERSE_B}


# ---------------------------------------------------------------------------
# Backtest configuration
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class BacktestConfig:
    universe: UniverseSpec = UNIVERSE_A

    # Signal
    k: int = 5                              # lookback == holding period
    signal_price: SignalPrice = "close"     # "hl2" is the bounce-resistant variant
    normalization: Normalization = "rank"
    skip_day: bool = True                   # signal through t-1, enter at open t+1

    # Portfolio
    n_per_side: Optional[int] = 10          # None => decile configuration
    weighting: Weighting = "equal"
    leverage: float = 2.0                   # gross, as a multiple of equity
    position_cap: float = 0.02              # decile config: max share of gross
    liquidity_cap_frac: float = 0.01        # max 1% of 20d median dollar volume

    # Accounting
    initial_capital: float = 1_000_000.0
    delist_policy: DelistPolicy = "carry_forward"
    # Stop the run once equity falls below this fraction of starting capital.
    # At that point target positions round to zero shares and the simulated
    # book is odd lots; the ruin date is the result worth reporting.
    ruin_floor_frac: float = 0.01
    max_abs_daily_move: float = 0.50        # flag suspected corporate actions

    # Data hygiene
    vol_window: int = 20
    adv_window: int = 20
    min_history: int = 60                   # trading days before a name is usable

    # Signal transformations used by the verification suite.  Kept on the
    # config so a verification run is a genuine re-run of the same engine.
    shuffle_signal: bool = False
    shuffle_seed: int = 0
    flip_signal: bool = False

    @property
    def costs(self) -> CostParams:
        return self.universe.costs

    @property
    def portfolio_label(self) -> str:
        return "decile" if self.n_per_side is None else f"top{self.n_per_side}"

    @property
    def config_label(self) -> str:
        skip = "skip" if self.skip_day else "noskip"
        return (f"U{self.universe.name}_k{self.k}_{self.portfolio_label}"
                f"_{self.weighting}_{self.signal_price}_{skip}"
                f"_costs{'ON' if self.costs.enabled else 'OFF'}")

    def with_costs(self, enabled: bool) -> "BacktestConfig":
        costs = replace(self.universe.costs, enabled=enabled)
        return replace(self, universe=replace(self.universe, costs=costs))

    def evolve(self, **kwargs) -> "BacktestConfig":
        return replace(self, **kwargs)


# The sweep the README demands be reported in full, never filtered to the best.
K_GRID: tuple[int, ...] = (1, 2, 3, 5, 10)
WEIGHTINGS: tuple[Weighting, ...] = ("equal", "invvol")
PORTFOLIO_CONFIGS: tuple[Optional[int], ...] = (10, 20, None)   # None == decile

START = "2015-01-01"
BENCHMARK = "SPY"

# Walk-forward: fit on 2015-2018, test 2019, roll forward one year.
WALKFORWARD_FIRST_TEST_YEAR = 2019
WALKFORWARD_TRAIN_START = 2015
