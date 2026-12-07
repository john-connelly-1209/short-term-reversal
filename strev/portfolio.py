"""Target portfolio construction.

Two configurations, both dollar-neutral and both run on both universes:

**Concentrated** (primary -- this is what is actually traded live)
    Top ``n`` names per side, ``n`` in {10, 20}.

**Decile** (research comparison)
    The full bottom and top deciles of the cross-sectional signal.

Three constraints, applied in this order:

1. *Position cap* -- decile configuration only: no name above 2% of gross.
   In the concentrated configuration size is set by construction (1/n of a
   leg), so the cap would never bind and single-name risk is controlled by
   the liquidity rule instead.
2. *Liquidity cap* -- no position above 1% of the name's 20-day median dollar
   volume.  This binds hard in Universe B and is exactly how capacity limits
   surface in the results.  Capped notional is **not** redistributed to other
   names: the shortfall is reported as unused gross, because in reality that
   capital cannot be deployed into the strategy at all.
3. *Whole shares* -- notional is truncated to a whole share count at the raw
   price, and the resulting share count defines the position.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from .config import BacktestConfig


@dataclass
class Targets:
    shares: pd.Series           # signed, whole shares, indexed by ticker
    notional: pd.Series         # signed dollars actually taken
    longs: pd.Index
    shorts: pd.Index
    stats: dict = field(default_factory=dict)


def _leg_weights(names: pd.Index, vol: pd.Series, weighting: str) -> pd.Series:
    if len(names) == 0:
        return pd.Series(dtype="float64")
    if weighting == "equal":
        return pd.Series(1.0 / len(names), index=names)
    if weighting == "invvol":
        v = vol.reindex(names).astype("float64")
        v = v.replace(0.0, np.nan)
        inv = 1.0 / v
        # A name with no volatility estimate gets the median inverse vol
        # rather than being dropped, which would silently shrink the leg.
        inv = inv.fillna(inv.median())
        total = inv.sum()
        if not np.isfinite(total) or total <= 0:
            return pd.Series(1.0 / len(names), index=names)
        return inv / total
    raise ValueError(f"unknown weighting {weighting!r}")


def _trim_to_neutral(shares: pd.Series, px: pd.Series,
                     tol_frac: float = 0.002, max_passes: int = 4) -> pd.Series:
    """Remove whole shares from the heavier leg until the legs match.

    Scaling cannot close the gap exactly once positions are integers, so the
    remainder is trimmed directly: take shares off the highest-priced holdings
    first, since each one closes more of the gap.  Terminates when the two legs
    are within ``tol_frac`` of gross, or when no single remaining share is
    small enough to remove without overshooting.
    """
    shares = shares.copy()
    for _ in range(max_passes):
        mv = shares * px
        lg = float(mv[mv > 0].sum())
        sg = float(-mv[mv < 0].sum())
        gross = lg + sg
        if gross <= 0:
            break
        excess = lg - sg
        if abs(excess) <= tol_frac * gross:
            break
        heavier = (shares > 0) if excess > 0 else (shares < 0)
        cand = px[heavier & (shares.abs() >= 1)].dropna().sort_values(ascending=False)
        if cand.empty:
            break
        remaining = abs(excess)
        cheapest = float(cand.iloc[-1])
        for tk, price in cand.items():
            if price <= 0 or remaining < price:
                continue
            q = min(int(remaining // price), int(abs(shares[tk])))
            if q <= 0:
                continue
            shares[tk] -= np.sign(shares[tk]) * q
            remaining -= q * price
            if remaining < cheapest:
                break
        if remaining >= abs(excess):        # no progress possible
            break
    return shares


def select_names(sig_row: pd.Series, eligible_row: pd.Series,
                 cfg: BacktestConfig) -> tuple[pd.Index, pd.Index]:
    """Long the highest signal (biggest recent decliners), short the lowest."""
    cand = sig_row.where(eligible_row.astype(bool)).dropna()
    if len(cand) < 4:
        return pd.Index([]), pd.Index([])

    if cfg.n_per_side is None:
        n = max(1, int(np.floor(len(cand) / 10)))
    else:
        n = cfg.n_per_side
        if 2 * n > len(cand):
            n = len(cand) // 2
        if n < 1:
            return pd.Index([]), pd.Index([])

    ordered = cand.sort_values(ascending=False)
    longs = ordered.index[:n]
    shorts = ordered.index[-n:]
    return longs, shorts


def build_targets(sig_row: pd.Series, eligible_row: pd.Series,
                  raw_price: pd.Series, adv_dollar: pd.Series,
                  vol_daily: pd.Series, equity: float,
                  cfg: BacktestConfig) -> Targets:
    """Signed whole-share targets for one rebalance."""
    longs, shorts = select_names(sig_row, eligible_row, cfg)
    if len(longs) == 0 or len(shorts) == 0:
        empty = pd.Series(dtype="float64")
        return Targets(shares=empty, notional=empty.copy(),
                       longs=pd.Index([]), shorts=pd.Index([]),
                       stats={"target_gross": 0.0, "deployed_gross": 0.0,
                              "capacity_utilisation": np.nan, "n_long": 0, "n_short": 0})

    gross_target = cfg.leverage * max(equity, 0.0)
    leg_gross = gross_target / 2.0

    w_long = _leg_weights(longs, vol_daily, cfg.weighting) * leg_gross
    w_short = _leg_weights(shorts, vol_daily, cfg.weighting) * leg_gross
    notional = pd.concat([w_long, -w_short])

    # 1. Position cap (decile configuration only).
    if cfg.n_per_side is None and gross_target > 0:
        cap = cfg.position_cap * gross_target
        notional = notional.clip(lower=-cap, upper=cap)

    # 2. Liquidity cap: 1% of 20-day median dollar volume.  Never disabled.
    liq_cap = (cfg.liquidity_cap_frac * adv_dollar.reindex(notional.index)).astype("float64")
    liq_cap = liq_cap.fillna(0.0)
    n_capped = int((notional.abs() > liq_cap + 1e-9).sum())
    uncapped_gross = float(notional.abs().sum())
    notional = np.sign(notional) * np.minimum(notional.abs(), liq_cap)

    # 2b. Restore dollar neutrality.  The liquidity cap bites asymmetrically --
    # the twenty biggest recent losers and the twenty biggest recent winners do
    # not have the same ADV -- so after capping, the legs no longer match.  A
    # book with a $1.0m long leg against a $0.6m short leg is not dollar
    # neutral and its P&L is not attributable to the reversal effect. Both legs
    # are scaled down to the smaller one; capacity is set by the tighter side,
    # and the shortfall shows up as unused gross.
    is_long = notional > 0
    long_gross = float(notional[is_long].sum())
    short_gross = float(-notional[~is_long].sum())
    leg = min(long_gross, short_gross)
    if leg <= 0:
        empty = pd.Series(dtype="float64")
        return Targets(shares=empty, notional=empty.copy(),
                       longs=pd.Index([]), shorts=pd.Index([]),
                       stats={"target_gross": float(gross_target),
                              "deployed_gross": 0.0,
                              "capacity_utilisation": 0.0,
                              "n_long": 0, "n_short": 0,
                              "n_intended": int(2 * cfg.n_per_side
                                                if cfg.n_per_side is not None
                                                else len(longs) + len(shorts)),
                              "reason_empty": "one leg fully capped out"})
    notional.loc[is_long] *= leg / long_gross
    notional.loc[~is_long] *= leg / short_gross

    # 3. Whole shares at the raw price.
    px = raw_price.reindex(notional.index).astype("float64").replace(0.0, np.nan)

    def to_shares(dollars: pd.Series) -> tuple[pd.Series, pd.Series]:
        sh = np.sign(dollars) * np.floor(dollars.abs() / px)
        sh = sh.replace([np.inf, -np.inf], np.nan).fillna(0.0)
        return sh, sh * px

    shares, rounded = to_shares(notional)

    # 3b. Repair neutrality after rounding.  Truncating to whole shares drops
    # any position worth less than one share, and it does not drop them evenly
    # across the two legs, so rounding reopens an imbalance that step 2b had
    # closed.  One proportional pass gets close; the greedy trim then removes
    # whole shares from the heavier leg until the legs match to within the
    # price of a single share, which is the best a whole-share book can do.
    n_sub_share = int(((notional.abs() > 0) & (shares.abs() == 0)).sum())

    lg = float(rounded[rounded > 0].sum())
    sg = float(-rounded[rounded < 0].sum())
    if lg > 0 and sg > 0 and abs(lg - sg) / (lg + sg) > 0.002:
        scale = pd.Series(1.0, index=rounded.index)
        heavier = rounded > 0 if lg > sg else rounded < 0
        scale[heavier] = min(lg, sg) / max(lg, sg)
        shares, rounded = to_shares(rounded * scale)

    shares = _trim_to_neutral(shares, px)
    notional = shares * px

    keep = shares.abs() > 0
    shares, notional = shares[keep], notional[keep]

    long_notional = float(notional[notional > 0].sum())
    short_notional = float(-notional[notional < 0].sum())
    deployed = long_notional + short_notional

    n_intended = (2 * cfg.n_per_side if cfg.n_per_side is not None
                  else len(longs) + len(shorts))
    stats = {
        "n_intended": int(n_intended),
        "target_gross": float(gross_target),
        "deployed_gross": deployed,
        "capacity_utilisation": deployed / gross_target if gross_target else np.nan,
        "long_notional": long_notional,
        "short_notional": short_notional,
        "dollar_imbalance": long_notional - short_notional,
        "n_long": int((notional > 0).sum()),
        "n_short": int((notional < 0).sum()),
        "n_liquidity_capped": n_capped,
        "gross_before_liquidity_cap": uncapped_gross,
        "leg_scale_long": leg / long_gross,
        "leg_scale_short": leg / short_gross,
        "n_dropped_sub_share": n_sub_share,
    }
    return Targets(shares=shares, notional=notional,
                   longs=notional.index[notional > 0],
                   shorts=notional.index[notional < 0], stats=stats)
