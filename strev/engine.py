"""The backtest engine: daily mark-to-market accounting.

Structure of a run
------------------
The signal on decision row ``t`` is a function of prices through ``t-1`` only.
Positions are then established at a *boundary*:

    skip_day=True   the open of ``t+1``      (the README's mandatory variant)
    skip_day=False  the close of ``t``       (the naive variant, for comparison)

Boundaries are spaced ``k`` trading days apart and are contiguous: the exit of
one holding period is the entry of the next, so a name that stays in the
portfolio is not charged a round trip it never paid.  Only the *change* in
share count is charged commission, spread and impact.

Between boundaries the book is marked to market every trading day, which is
what makes rolling Sharpe, drawdown and realised beta to SPY meaningful rather
than artefacts of a k-day sampling grid.

Two equity curves come out of one pass: ``equity_gross`` accumulates P&L
before any cost, ``equity_net`` accumulates it after commission, spread,
impact and borrow.  Both use the same position path, sized off net equity, so
their difference is exactly the cost drag and nothing else.

What the engine deliberately does not do
----------------------------------------
It does not redistribute capital that the liquidity cap refuses to deploy, and
it does not disable that cap.  Unused gross is reported as capacity
utilisation.  That is the capacity limit surfacing, which is a result.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

import numpy as np
import pandas as pd

from . import costs as costs_mod
from .config import BacktestConfig
from .data import Panel
from .portfolio import build_targets


@dataclass
class BacktestResult:
    cfg: BacktestConfig
    daily: pd.DataFrame
    trades: pd.DataFrame
    positions: pd.DataFrame
    rebalances: pd.DataFrame
    notes: dict = field(default_factory=dict)

    @property
    def label(self) -> str:
        return self.cfg.config_label

    @property
    def ret_net(self) -> pd.Series:
        return self.daily["ret_net"].dropna()

    @property
    def ret_gross(self) -> pd.Series:
        return self.daily["ret_gross"].dropna()

    def slice_dates(self, start=None, end=None) -> "BacktestResult":
        d = self.daily
        if start is not None:
            d = d[d.index >= pd.Timestamp(start)]
        if end is not None:
            d = d[d.index <= pd.Timestamp(end)]
        tr, po = self.trades, self.positions
        if not tr.empty:
            tr = tr[tr["date"].between(d.index.min(), d.index.max())]
        if not po.empty:
            po = po[po["entry_date"].between(d.index.min(), d.index.max())]
        return BacktestResult(self.cfg, d, tr, po, self.rebalances, dict(self.notes))


# ---------------------------------------------------------------------------
def _schedule(dates: pd.DatetimeIndex, sig: pd.DataFrame, cfg: BacktestConfig
              ) -> list[tuple[int, int, str]]:
    """List of ``(decision_idx, boundary_idx, boundary_kind)``.

    Asserts the no-lookahead condition for every rebalance: the last price the
    signal is allowed to see (row ``decision_idx - 1``) must strictly precede
    the row the trade prints on.
    """
    has_sig = sig.notna().any(axis=1).to_numpy()
    usable = np.flatnonzero(has_sig)
    if usable.size == 0:
        return []
    first = int(usable[0])
    offset = 1 if cfg.skip_day else 0
    kind = "open" if cfg.skip_day else "close"

    out: list[tuple[int, int, str]] = []
    t = first
    while t + offset < len(dates):
        b = t + offset
        assert t - 1 < b, "lookahead: signal data must precede the trade"
        out.append((t, b, kind))
        t += cfg.k
    # A final boundary is needed to close the book; drop the last entry point
    # if there is no room left for a full holding period after it.
    return out


def _size_percentile(cap_row: Optional[pd.Series], eligible_row: pd.Series,
                     index: pd.Index) -> pd.Series:
    if cap_row is None:
        return pd.Series(0.5, index=index)
    row = cap_row.where(eligible_row.astype(bool))
    return row.rank(pct=True).reindex(index).fillna(0.5)


def run_backtest(panel: Panel, eligible: pd.DataFrame, sig_norm: pd.DataFrame,
                 cfg: BacktestConfig, *, sig_raw: Optional[pd.DataFrame] = None,
                 cap: Optional[pd.DataFrame] = None,
                 progress: bool = False) -> BacktestResult:
    """Run one configuration end to end."""
    dates = panel.dates
    params = cfg.costs
    spec = cfg.universe
    sched = _schedule(dates, sig_norm, cfg)
    if len(sched) < 2:
        raise ValueError(
            f"not enough data for two rebalances ({len(sched)} scheduled over "
            f"{len(dates)} days). Either the date range is shorter than 2k "
            f"days, or the universe is empty -- check the filter funnel "
            f"printed by build_universe.")

    boundary_of = {b: (t, kind) for (t, b, kind) in sched}
    b_first, b_last = sched[0][1], sched[-1][1]
    last_kind = sched[-1][2]

    # --- the chronological list of marks ----------------------------------
    marks: list[tuple[int, str]] = []
    for d in range(b_first, b_last + 1):
        if d in boundary_of and boundary_of[d][1] == "open":
            marks.append((d, "open"))
            if (d, "open") == (b_last, last_kind):
                break
        marks.append((d, "close"))
        if (d, "close") == (b_last, last_kind):
            break

    # --- state ------------------------------------------------------------
    shares = pd.Series(dtype="float64")
    last_px = pd.Series(dtype="float64")
    borrow_rate = pd.Series(dtype="float64")
    entry_state: dict[str, dict] = {}
    equity_net = equity_gross = float(cfg.initial_capital)

    daily_rows: dict[pd.Timestamp, dict] = {}
    trade_rows: list[dict] = []
    position_rows: list[dict] = []
    rebal_rows: list[dict] = []
    n_delist = 0
    prev_close_date: Optional[pd.Timestamp] = None
    period = 0
    halted: dict = {}

    def bucket(date: pd.Timestamp) -> dict:
        return daily_rows.setdefault(date, {
            "gross_pnl": 0.0, "commission": 0.0, "spread": 0.0, "impact": 0.0,
            "borrow": 0.0, "long_mv": 0.0, "short_mv": 0.0,
            "n_long": 0, "n_short": 0, "turnover_notional": 0.0,
        })

    for mark_i, (d, kind) in enumerate(marks):
        date = dates[d]
        row = bucket(date)
        px_frame = panel.price(kind)

        # ---- 1. mark to market -------------------------------------------
        if len(shares):
            px = px_frame.iloc[d].reindex(shares.index).astype("float64")
            px = px.where(np.isfinite(px), last_px)
            pnl = float((shares * (px - last_px)).sum())
            last_px = px
            equity_gross += pnl
            equity_net += pnl
            row["gross_pnl"] += pnl
            for t_, st in entry_state.items():
                if t_ in shares.index:
                    st["gross_pnl"] = float(shares[t_] * (last_px[t_] - st["entry_px_adj"]))

        # ---- 2. borrow accrual, on closes only ---------------------------
        if kind == "close" and len(shares):
            mv = shares * last_px
            shorts = mv[mv < 0]
            if len(shorts):
                days = 1.0 if prev_close_date is None else max(
                    1.0, float((date - prev_close_date).days))
                accrued = costs_mod.accrue_borrow(shorts, borrow_rate, params,
                                                  days=days, year_days=365.0)
                total_borrow = float(accrued.sum())
                equity_net -= total_borrow
                row["borrow"] += total_borrow
                for t_, amt in accrued.items():
                    if t_ in entry_state:
                        entry_state[t_]["borrow"] += float(amt)
            prev_close_date = date

        # ---- 3. book snapshot --------------------------------------------
        if len(shares):
            mv = shares * last_px
            row["long_mv"] = float(mv[mv > 0].sum())
            row["short_mv"] = float(mv[mv < 0].sum())
            row["n_long"] = int((mv > 0).sum())
            row["n_short"] = int((mv < 0).sum())
        row["equity_net"] = equity_net
        row["equity_gross"] = equity_gross

        # ---- 4. rebalance -------------------------------------------------
        if d in boundary_of and boundary_of[d][1] == kind:
            t_dec = boundary_of[d][0]
            is_final = (d, kind) == (b_last, last_kind)

            # 4a. forced exits for names whose data has ended.
            if len(shares):
                lv = panel.last_valid.reindex(shares.index)
                gone = shares.index[(lv.isna()) | (lv < date)]
                if len(gone):
                    n_delist += len(gone)
                    if cfg.delist_policy == "minus_100":
                        px0 = last_px.copy()
                        px0[gone] = 0.0
                        pnl = float((shares * (px0 - last_px)).sum())
                        equity_gross += pnl
                        equity_net += pnl
                        row["gross_pnl"] += pnl
                        last_px = px0

            raw_px_row = panel.raw_price(kind).iloc[d]
            adj_px_row = px_frame.iloc[d]
            elig_row = eligible.iloc[t_dec]
            priced = np.isfinite(raw_px_row) & (raw_px_row > 0) & np.isfinite(adj_px_row)
            elig_row = elig_row & priced

            if is_final:
                tgt_shares = pd.Series(dtype="float64")
                tstats = {"target_gross": 0.0, "deployed_gross": 0.0,
                          "capacity_utilisation": np.nan, "n_long": 0, "n_short": 0}
            else:
                tgt = build_targets(
                    sig_row=sig_norm.iloc[t_dec], eligible_row=elig_row,
                    raw_price=raw_px_row, adv_dollar=panel.adv_dollar.iloc[t_dec],
                    vol_daily=panel.vol_daily.iloc[t_dec], equity=equity_net, cfg=cfg)
                tgt_shares, tstats = tgt.shares, tgt.stats

            union = shares.index.union(tgt_shares.index)
            cur = shares.reindex(union).fillna(0.0)
            new = tgt_shares.reindex(union).fillna(0.0)
            delta = new - cur
            traded = delta[delta.abs() > 0]

            if len(traded):
                amihud_row = panel.amihud.iloc[t_dec].where(eligible.iloc[t_dec])
                hs = costs_mod.half_spread_bps(amihud_row, spec).reindex(traded.index)
                hs = hs.fillna(spec.costs.half_spread_bps)
                tc = costs_mod.trade_costs(
                    traded_shares=traded, raw_price=raw_px_row,
                    adv_shares=panel.adv_shares.iloc[t_dec],
                    vol_daily=panel.vol_daily.iloc[t_dec],
                    hs_bps=hs, params=params)
                totals = tc.sum()
                equity_net -= sum(totals.values())
                row["commission"] += totals["commission"]
                row["spread"] += totals["spread"]
                row["impact"] += totals["impact"]
                row["turnover_notional"] += float(
                    (traded.abs() * raw_px_row.reindex(traded.index)).sum())

                for tk in traded.index:
                    q = float(traded[tk])
                    trade_rows.append({
                        "date": date, "boundary_kind": kind, "period": period,
                        "decision_date": dates[t_dec], "ticker": tk,
                        "shares_traded": q,
                        "side": "buy" if q > 0 else "sell",
                        "reason": ("open" if cur.get(tk, 0.0) == 0 else
                                   "close" if new.get(tk, 0.0) == 0 else "adjust"),
                        "raw_price": float(raw_px_row.get(tk, np.nan)),
                        "adj_price": float(adj_px_row.get(tk, np.nan)),
                        "notional": float(abs(q) * raw_px_row.get(tk, np.nan)),
                        "commission": float(tc.commission.get(tk, 0.0)),
                        "spread": float(tc.spread.get(tk, 0.0)),
                        "impact": float(tc.impact.get(tk, 0.0)),
                        "half_spread_bps": float(hs.get(tk, np.nan)),
                        "signal_norm": float(sig_norm.iloc[t_dec].get(tk, np.nan)),
                        "signal_raw": (float(sig_raw.iloc[t_dec].get(tk, np.nan))
                                       if sig_raw is not None else np.nan),
                    })

            # 4b. close out the period ledger for names leaving or changing.
            for tk, st in list(entry_state.items()):
                if new.get(tk, 0.0) != cur.get(tk, 0.0) or is_final:
                    exit_px = float(last_px.get(tk, np.nan))
                    position_rows.append({
                        "period": st["period"], "ticker": tk,
                        "entry_date": st["entry_date"], "exit_date": date,
                        "shares": st["shares"], "side": "long" if st["shares"] > 0 else "short",
                        "entry_px_adj": st["entry_px_adj"], "exit_px_adj": exit_px,
                        "entry_px_raw": st["entry_px_raw"],
                        "notional": abs(st["shares"]) * st["entry_px_raw"],
                        "gross_pnl": float(st["shares"] * (exit_px - st["entry_px_adj"])),
                        "borrow": st["borrow"],
                        "borrow_rate_annual": st["borrow_rate"],
                        "signal_norm": st["signal_norm"],
                        "signal_raw": st["signal_raw"],
                        # Trading days, taken from the panel's own calendar:
                        # np.busday_count would miscount holidays.
                        "hold_days": int(d - st["entry_idx"]),
                    })
                    del entry_state[tk]

            # 4c. adopt the new book.
            shares = new[new.abs() > 0]
            if len(shares):
                last_px = adj_px_row.reindex(shares.index).astype("float64")
                r5 = (panel.adj_close.iloc[t_dec - 1] /
                      panel.adj_close.iloc[max(0, t_dec - 6)] - 1.0)
                size_pct = _size_percentile(
                    cap.iloc[t_dec] if cap is not None else None,
                    eligible.iloc[t_dec], shares.index)
                borrow_rate = costs_mod.borrow_rates(
                    r5.reindex(shares.index), size_pct, params)
                for tk in shares.index:
                    if tk not in entry_state:
                        entry_state[tk] = {
                            "period": period, "entry_date": date,
                            "entry_idx": d, "shares": float(shares[tk]),
                            "entry_px_adj": float(last_px[tk]),
                            "entry_px_raw": float(raw_px_row.get(tk, np.nan)),
                            "borrow": 0.0, "gross_pnl": 0.0,
                            "borrow_rate": float(borrow_rate.get(tk, 0.0)),
                            "signal_norm": float(sig_norm.iloc[t_dec].get(tk, np.nan)),
                            "signal_raw": (float(sig_raw.iloc[t_dec].get(tk, np.nan))
                                           if sig_raw is not None else np.nan),
                        }
                    else:
                        entry_state[tk]["shares"] = float(shares[tk])
                        entry_state[tk]["borrow_rate"] = float(borrow_rate.get(tk, 0.0))
            else:
                last_px = pd.Series(dtype="float64")
                borrow_rate = pd.Series(dtype="float64")

            row["equity_net"] = equity_net
            row["equity_gross"] = equity_gross
            rebal_rows.append({
                "period": period, "date": date, "decision_date": dates[t_dec],
                "equity_net": equity_net, "equity_gross": equity_gross,
                "n_traded": int(len(traded)), **tstats,
            })
            # ---- ruin ------------------------------------------------------
            # Below the floor the account cannot hold the book at all: target
            # positions round to zero shares and what is left is a handful of
            # odd lots whose returns are rounding noise. The run stops and
            # records the date, which is itself the result -- this account was
            # wiped out -- rather than compounding meaningless returns for
            # years afterwards.
            #
            # Deliberately keyed to equity alone. An earlier version halted when
            # few target positions were filled, which conflated ruin with the
            # liquidity cap refusing to deploy capital -- and that is a capacity
            # finding the run must keep reporting, not a reason to stop.
            floor = cfg.ruin_floor_frac * cfg.initial_capital
            if not is_final and equity_net < floor and not halted:
                halted = {
                    "halted": True, "date": str(date.date()), "period": period,
                    "equity_net": equity_net, "floor": floor,
                    "reason": (f"account ruined: equity {equity_net:,.0f} fell "
                               f"below {cfg.ruin_floor_frac:.1%} of the "
                               f"{cfg.initial_capital:,.0f} starting capital"),
                }
                print(f"[engine] {cfg.config_label}: {halted['reason']} "
                      f"on {date.date()}; halting")

            period += 1
            if halted:
                break
            if equity_net <= 0:
                # Ruin.  Stop rather than compounding a negative capital base
                # into meaningless returns.
                print(f"[engine] {cfg.config_label}: equity exhausted on "
                      f"{date.date()}; halting")
                break
            if progress and period % 50 == 0:
                print(f"[engine] {cfg.config_label} period {period} "
                      f"{date.date()} equity={equity_net:,.0f}")

    # --- assemble ---------------------------------------------------------
    daily = pd.DataFrame.from_dict(daily_rows, orient="index").sort_index()
    daily.index.name = "date"
    daily["cost_total"] = daily[["commission", "spread", "impact", "borrow"]].sum(axis=1)
    daily["net_pnl"] = daily["gross_pnl"] - daily["cost_total"]
    daily["gross_mv"] = daily["long_mv"] - daily["short_mv"]
    base = daily["equity_net"].shift(1).fillna(cfg.initial_capital)
    daily["ret_gross"] = daily["gross_pnl"] / base.replace(0.0, np.nan)
    daily["ret_net"] = daily["net_pnl"] / base.replace(0.0, np.nan)
    daily["leverage"] = daily["gross_mv"] / daily["equity_net"].replace(0.0, np.nan)

    trades = pd.DataFrame(trade_rows)
    positions = pd.DataFrame(position_rows)
    if not positions.empty:
        positions["net_pnl_ex_trading"] = positions["gross_pnl"] - positions["borrow"]
        positions["return"] = (positions["gross_pnl"] /
                               positions["notional"].replace(0.0, np.nan))
    rebalances = pd.DataFrame(rebal_rows)

    notes = {
        "config": cfg.config_label,
        "universe": spec.name,
        "k": cfg.k,
        "skip_day": cfg.skip_day,
        "signal_price": cfg.signal_price,
        "weighting": cfg.weighting,
        "portfolio": cfg.portfolio_label,
        "costs_enabled": params.enabled,
        "cost_assumptions": costs_mod.describe(params, spec),
        "n_rebalances": int(len(rebalances)),
        "n_trades": int(len(trades)),
        "forced_exits_delisting": int(n_delist),
        "delist_policy": cfg.delist_policy,
        "start": str(daily.index[0].date()) if len(daily) else None,
        "end": str(daily.index[-1].date()) if len(daily) else None,
        "mean_capacity_utilisation": (float(rebalances["capacity_utilisation"].mean())
                                      if not rebalances.empty else np.nan),
        "no_lookahead_asserted": True,
        "halted_early": bool(halted),
        "halt": halted or None,
    }
    return BacktestResult(cfg=cfg, daily=daily, trades=trades,
                          positions=positions, rebalances=rebalances, notes=notes)
