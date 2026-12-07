"""Cost model.

Costs are the result of this project, not a footnote, so every component is
computed per name and retained per trade rather than netted into a single
number.  Four components:

commission
    $0.005 per share, charged on every share traded, each way.

half spread
    Paid on entry and again on exit.  Not a constant: the floor from the
    universe spec is scaled up to the cap by the name's Amihud illiquidity
    percentile within that day's cross-section, so Universe A spans roughly
    5-15 bps and Universe B roughly 50-150 bps, as the README specifies.

market impact
    ``impact_bps = c * sqrt(order_shares / ADV_shares) * sigma_daily_bps``
    with ``c = 0.5``.  Square-root law; the coefficient is the standard
    calibration from Almgren, Thum, Hauptmann & Li (2005) and Torre & Ferrari
    (1997), both of which express impact in units of daily volatility.

short borrow
    Endogenous, and this is the component that matters.  A flat rate in
    Universe B would miss the entire point: the short leg shorts names that
    just spiked, and small caps that just spiked are the most expensive borrow
    in the market.  The rate rises with the recent up-move and falls with
    size, so the cost is *correlated with the signal itself*.

Setting ``CostParams.enabled = False`` zeroes all four.  That is the
competition platform, and the costs-ON minus costs-OFF difference is the
friction estimate the project exists to produce.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from .config import CostParams, UniverseSpec


@dataclass
class TradeCosts:
    """Dollar costs for one rebalance, indexed by ticker."""

    commission: pd.Series
    spread: pd.Series
    impact: pd.Series

    @property
    def total(self) -> pd.Series:
        return self.commission + self.spread + self.impact

    def sum(self) -> dict[str, float]:
        return {
            "commission": float(self.commission.sum()),
            "spread": float(self.spread.sum()),
            "impact": float(self.impact.sum()),
        }


def _zeros_like(index) -> pd.Series:
    return pd.Series(0.0, index=index, dtype="float64")


# ---------------------------------------------------------------------------
# Spread
# ---------------------------------------------------------------------------
def half_spread_bps(amihud_row: pd.Series, spec: UniverseSpec) -> pd.Series:
    """Per-name half-spread in bps, interpolated between floor and cap.

    Amihud illiquidity is the ranking variable; the percentile is taken within
    the day's own cross-section so the mapping is not sensitive to the
    absolute scale of the measure.
    """
    floor = spec.costs.half_spread_bps
    cap = max(spec.half_spread_cap_bps, floor)
    pct = amihud_row.rank(pct=True)
    return (floor + (cap - floor) * pct.fillna(0.5)).astype("float64")


# ---------------------------------------------------------------------------
# Impact
# ---------------------------------------------------------------------------
def impact_bps(order_shares: pd.Series, adv_shares: pd.Series,
               vol_daily: pd.Series, coef: float) -> pd.Series:
    """Square-root market impact in basis points of traded notional."""
    participation = (order_shares.abs() / adv_shares.replace(0.0, np.nan)).clip(upper=1.0)
    sigma_bps = vol_daily.fillna(vol_daily.median()) * 1e4
    return (coef * np.sqrt(participation.fillna(0.0)) * sigma_bps).fillna(0.0)


# ---------------------------------------------------------------------------
# Trade costs
# ---------------------------------------------------------------------------
def trade_costs(traded_shares: pd.Series, raw_price: pd.Series,
                adv_shares: pd.Series, vol_daily: pd.Series,
                hs_bps: pd.Series, params: CostParams) -> TradeCosts:
    """Commission, spread and impact in dollars for one set of trades."""
    idx = traded_shares.index
    if not params.enabled:
        z = _zeros_like(idx)
        return TradeCosts(commission=z, spread=z.copy(), impact=z.copy())

    shares = traded_shares.abs()
    notional = shares * raw_price.reindex(idx).astype("float64")

    commission = shares * params.commission_per_share
    spread = notional * (hs_bps.reindex(idx).fillna(hs_bps.median()) / 1e4)
    imp_bps = impact_bps(shares, adv_shares.reindex(idx), vol_daily.reindex(idx),
                         params.impact_coef)
    impact = notional * (imp_bps / 1e4)

    return TradeCosts(
        commission=commission.fillna(0.0),
        spread=spread.fillna(0.0),
        impact=impact.fillna(0.0),
    )


# ---------------------------------------------------------------------------
# Short borrow
# ---------------------------------------------------------------------------
def borrow_rates(recent_return: pd.Series, size_percentile: pd.Series,
                 params: CostParams) -> pd.Series:
    """Annualised borrow rate per name.

        rate = clip(base * exp(ret_beta * up_move / 10%
                               + size_beta * (1 - size_percentile)),
                    floor, cap)

    Only the *upward* part of the recent move raises the rate: a name that
    fell 20% is not hard to borrow because it fell.  ``size_percentile`` is
    1.0 for the largest name in the day's cross-section and 0.0 for the
    smallest, so the second term is largest for the smallest names.
    """
    if not params.enabled:
        return _zeros_like(recent_return.index)

    up = recent_return.fillna(0.0).clip(lower=0.0)
    small = (1.0 - size_percentile.fillna(0.5)).clip(lower=0.0, upper=1.0)
    raw = params.borrow_base_annual * np.exp(
        params.borrow_ret_beta * (up / 0.10) + params.borrow_size_beta * small)
    return raw.clip(lower=params.borrow_floor_annual,
                    upper=params.borrow_cap_annual).astype("float64")


def accrue_borrow(short_market_value: pd.Series, rates: pd.Series,
                  params: CostParams, days: float = 1.0,
                  year_days: float = 252.0) -> pd.Series:
    """Dollar borrow cost for ``days`` of holding, on short notional only."""
    if not params.enabled:
        return _zeros_like(short_market_value.index)
    mv = short_market_value.abs().astype("float64")
    return mv * rates.reindex(mv.index).fillna(0.0) * (days / year_days)


# ---------------------------------------------------------------------------
# Reporting helper
# ---------------------------------------------------------------------------
def describe(params: CostParams, spec: UniverseSpec) -> dict:
    """Flat dict of the cost assumptions, for the run manifest."""
    return {
        "enabled": params.enabled,
        "commission_per_share": params.commission_per_share,
        "half_spread_bps_floor": params.half_spread_bps,
        "half_spread_bps_cap": spec.half_spread_cap_bps,
        "impact_model": "impact_bps = c * sqrt(shares/ADV) * sigma_daily_bps",
        "impact_coef": params.impact_coef,
        "impact_calibration": ("Almgren, Thum, Hauptmann & Li (2005); "
                               "Torre & Ferrari (1997) BARRA market impact"),
        "borrow_model": ("base * exp(ret_beta * max(0, ret_5d)/0.10 "
                         "+ size_beta * (1 - size_pct)), clipped"),
        "borrow_base_annual": params.borrow_base_annual,
        "borrow_ret_beta": params.borrow_ret_beta,
        "borrow_size_beta": params.borrow_size_beta,
        "borrow_floor_annual": params.borrow_floor_annual,
        "borrow_cap_annual": params.borrow_cap_annual,
    }
