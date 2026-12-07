"""The diagnostic plots and tables listed in the README.

Every function writes a PNG *and* the CSV behind it, so nothing in the
presentation is a picture without a number underneath it.

    1  cumulative gross and net equity curves
    2  live vs backtest-costs-off vs backtest-costs-on   (see live.py)
    3  decile spread: average forward return by signal decile
    4  reversal magnitude vs illiquidity (the conditional test of the mechanism)
    5  skip-day vs no-skip: the bid-ask bounce contribution
    6  capacity curve: net Sharpe vs assumed AUM
    7  median MFE by day since entry                     (see mfe.py)
    8  concentrated vs decile Sharpe
    9  rolling 60-day Sharpe
   10  realised beta to SPY over time
"""
from __future__ import annotations

from pathlib import Path
from typing import Iterable, Optional, Sequence

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from . import metrics, signals as sig_mod
from .config import BacktestConfig
from .data import Panel

plt.rcParams.update({
    "figure.figsize": (10, 5.5), "figure.dpi": 130,
    "axes.grid": True, "grid.alpha": 0.25, "axes.spines.top": False,
    "axes.spines.right": False, "font.size": 10,
})

RESULTS = Path(__file__).resolve().parent.parent / "results"


def _save(fig, path: Path, data: Optional[pd.DataFrame] = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.tight_layout()
    fig.savefig(path, bbox_inches="tight")
    plt.close(fig)
    if data is not None:
        data.to_csv(path.with_suffix(".csv"))
    print(f"[plot] {path.relative_to(RESULTS.parent)}")
    return path


# ---------------------------------------------------------------------------
# 1. Equity curves
# ---------------------------------------------------------------------------
def equity_curves(results: Sequence, outdir: Path, filename: str = "01_equity_curves.png",
                  title: str = "Cumulative equity, gross and net") -> Path:
    fig, ax = plt.subplots()
    frames = {}
    for res in results:
        d = res.daily
        base = res.cfg.initial_capital
        ax.plot(d.index, d["equity_gross"] / base, lw=1.4,
                label=f"{res.label} — gross")
        ax.plot(d.index, d["equity_net"] / base, lw=1.4, ls="--",
                label=f"{res.label} — net")
        frames[f"{res.label}_gross"] = d["equity_gross"] / base
        frames[f"{res.label}_net"] = d["equity_net"] / base
    ax.axhline(1.0, color="k", lw=0.8, alpha=0.4)
    ax.set_ylabel("equity (x initial capital)")
    ax.set_title(title)
    ax.legend(fontsize=7, ncol=2)
    return _save(fig, outdir / filename, pd.DataFrame(frames))


# ---------------------------------------------------------------------------
# 3. Decile spread
# ---------------------------------------------------------------------------
def decile_spread(panel: Panel, eligible: pd.DataFrame, cfg: BacktestConfig,
                  outdir: Path, n_buckets: int = 10,
                  filename: str = "03_decile_spread.png") -> tuple[Path, pd.DataFrame]:
    """Average forward return by signal decile.

    A monotone staircase is evidence of a real effect.  A result driven only
    by the two extreme buckets is more likely noise or microstructure, and the
    plot is drawn so that distinction is visible rather than asserted.
    """
    raw, norm = sig_mod.build_signal(panel, eligible, cfg)
    fwd = sig_mod.forward_return(panel, cfg.k, skip_day=cfg.skip_day)
    lab = sig_mod.decile_labels(norm, eligible, n_buckets)

    rows = []
    for b in range(n_buckets):
        sel = fwd.where(lab == b)
        daily_mean = sel.mean(axis=1).dropna()
        rows.append({
            "decile": b,
            "mean_fwd_return": float(daily_mean.mean()),
            "median_fwd_return": float(daily_mean.median()),
            "std_of_daily_mean": float(daily_mean.std(ddof=1)),
            "t_stat_across_days": float(
                daily_mean.mean() / (daily_mean.std(ddof=1) / np.sqrt(len(daily_mean)))
            ) if len(daily_mean) > 2 else np.nan,
            "n_days": int(len(daily_mean)),
            "avg_names_per_day": float((lab == b).sum(axis=1).mean()),
        })
    tbl = pd.DataFrame(rows).set_index("decile")

    long_short = (fwd.where(lab == n_buckets - 1).mean(axis=1)
                  - fwd.where(lab == 0).mean(axis=1)).dropna()
    tbl.attrs["long_short_mean"] = float(long_short.mean())
    tbl.attrs["long_short_t"] = float(
        long_short.mean() / (long_short.std(ddof=1) / np.sqrt(len(long_short))))

    fig, ax = plt.subplots()
    colors = ["#c0392b"] + ["#7f8c8d"] * (n_buckets - 2) + ["#27ae60"]
    ax.bar(tbl.index, tbl["mean_fwd_return"] * 1e4, color=colors)
    ax.axhline(0, color="k", lw=0.8)
    ax.set_xlabel(f"signal decile (0 = biggest recent winners / short leg, "
                  f"{n_buckets - 1} = biggest recent losers / long leg)")
    ax.set_ylabel(f"mean {cfg.k}-day forward return (bps)")
    ax.set_title(f"Decile spread — Universe {cfg.universe.name}, k={cfg.k}, "
                 f"{'skip-day' if cfg.skip_day else 'no skip'}\n"
                 f"long-short = {long_short.mean() * 1e4:.0f} bps "
                 f"(t = {tbl.attrs['long_short_t']:.1f})")
    path = _save(fig, outdir / filename, tbl)
    return path, tbl


# ---------------------------------------------------------------------------
# 4. Reversal magnitude vs illiquidity
# ---------------------------------------------------------------------------
def reversal_vs_illiquidity(panel: Panel, eligible: pd.DataFrame,
                            cfg: BacktestConfig, outdir: Path, n_buckets: int = 5,
                            filename: str = "04_reversal_vs_illiquidity.png"
                            ) -> tuple[Path, pd.DataFrame]:
    """The conditional test of the liquidity-provision mechanism.

    Sort names by Amihud illiquidity into buckets; inside each bucket compute
    the decile long-short spread.  If reversal does not strengthen as liquidity
    worsens, the liquidity-provision story is wrong *even if the P&L is
    positive*, and the README asks for that stated explicitly.
    """
    raw, norm = sig_mod.build_signal(panel, eligible, cfg)
    fwd = sig_mod.forward_return(panel, cfg.k, skip_day=cfg.skip_day)
    elig = eligible.reindex_like(norm).fillna(False)

    illiq_rank = panel.amihud.where(elig).rank(axis=1, pct=True)
    rows = []
    for b in range(n_buckets):
        lo, hi = b / n_buckets, (b + 1) / n_buckets
        in_bucket = (illiq_rank > lo) & (illiq_rank <= hi) if b else (illiq_rank <= hi)
        sig_b = norm.where(in_bucket & elig)
        lab_b = sig_mod.decile_labels(sig_b, in_bucket & elig, 5)
        top = fwd.where(lab_b == 4).mean(axis=1)
        bot = fwd.where(lab_b == 0).mean(axis=1)
        spread = (top - bot).dropna()
        rows.append({
            "illiquidity_bucket": b,
            "bucket_label": f"{int(lo * 100)}-{int(hi * 100)}%",
            "mean_amihud": float(panel.amihud.where(in_bucket).stack().mean()),
            "long_short_bps": float(spread.mean() * 1e4),
            "t_stat": float(spread.mean() / (spread.std(ddof=1) / np.sqrt(len(spread))))
            if len(spread) > 2 else np.nan,
            "n_days": int(len(spread)),
            "avg_names_per_day": float(in_bucket.sum(axis=1).mean()),
        })
    tbl = pd.DataFrame(rows).set_index("illiquidity_bucket")

    monotone = bool(tbl["long_short_bps"].is_monotonic_increasing)
    rho = float(pd.Series(tbl.index).corr(tbl["long_short_bps"].reset_index(drop=True),
                                          method="spearman"))
    tbl.attrs["monotone_increasing"] = monotone
    tbl.attrs["spearman_rho"] = rho

    fig, ax = plt.subplots()
    ax.bar(tbl.index, tbl["long_short_bps"], color="#2980b9")
    ax.axhline(0, color="k", lw=0.8)
    ax.set_xticks(tbl.index)
    ax.set_xticklabels(tbl["bucket_label"])
    ax.set_xlabel("Amihud illiquidity bucket (left = most liquid)")
    ax.set_ylabel(f"quintile long-short {cfg.k}-day return (bps)")
    ax.set_title(f"Reversal magnitude vs illiquidity — Universe {cfg.universe.name}\n"
                 f"monotone increasing: {monotone}   Spearman rho = {rho:+.2f}")
    path = _save(fig, outdir / filename, tbl)
    return path, tbl


# ---------------------------------------------------------------------------
# 5. Skip-day vs no-skip
# ---------------------------------------------------------------------------
def bounce_contribution(results_by_skip: dict, outdir: Path,
                        filename: str = "05_skip_vs_noskip.png"
                        ) -> tuple[Path, pd.DataFrame]:
    """Quantify the bid-ask bounce by differencing skip and no-skip runs.

    ``results_by_skip`` maps a label -> ``(no_skip_result, skip_result)``.
    The gap between them is the part of the naive result that comes from the
    closing print landing on alternating sides of the spread, which is not
    tradeable because you buy at the ask and sell at the bid.
    """
    rows = []
    for label, (noskip, skip) in results_by_skip.items():
        rows.append({
            "series": label,
            "sharpe_gross_noskip": metrics.sharpe(noskip.ret_gross),
            "sharpe_gross_skip": metrics.sharpe(skip.ret_gross),
            "sharpe_net_noskip": metrics.sharpe(noskip.ret_net),
            "sharpe_net_skip": metrics.sharpe(skip.ret_net),
            "ann_return_gross_noskip": metrics.annualised_return(noskip.ret_gross),
            "ann_return_gross_skip": metrics.annualised_return(skip.ret_gross),
        })
    tbl = pd.DataFrame(rows).set_index("series")
    tbl["bounce_contribution_sharpe_gross"] = (tbl["sharpe_gross_noskip"]
                                               - tbl["sharpe_gross_skip"])
    tbl["bounce_contribution_ann_return"] = (tbl["ann_return_gross_noskip"]
                                             - tbl["ann_return_gross_skip"])

    fig, ax = plt.subplots()
    x = np.arange(len(tbl))
    w = 0.35
    ax.bar(x - w / 2, tbl["sharpe_gross_noskip"], w, label="no skip (enter at close t)",
           color="#e67e22")
    ax.bar(x + w / 2, tbl["sharpe_gross_skip"], w, label="skip a day (enter at open t+1)",
           color="#2c3e50")
    ax.set_xticks(x)
    ax.set_xticklabels(tbl.index, rotation=20, ha="right", fontsize=8)
    ax.axhline(0, color="k", lw=0.8)
    ax.set_ylabel("gross Sharpe")
    ax.set_title("Bid-ask bounce contribution: the gap is untradeable")
    ax.legend(fontsize=8)
    path = _save(fig, outdir / filename, tbl)
    return path, tbl


# ---------------------------------------------------------------------------
# 6. Capacity curve
# ---------------------------------------------------------------------------
def capacity_curve(run_fn, aum_grid: Iterable[float], outdir: Path,
                   filename: str = "06_capacity_curve.png"
                   ) -> tuple[Path, pd.DataFrame]:
    """Net Sharpe as a function of assumed AUM.

    ``run_fn(aum)`` must return a :class:`BacktestResult` for that capital
    base.  The curve falls because the liquidity cap starts refusing to deploy
    capital and because square-root impact grows with order size; where it
    crosses zero is the strategy's capacity.
    """
    rows = []
    for aum in aum_grid:
        res = run_fn(float(aum))
        rows.append({
            "aum": float(aum),
            "sharpe_gross": metrics.sharpe(res.ret_gross),
            "sharpe_net": metrics.sharpe(res.ret_net),
            "ann_return_net": metrics.annualised_return(res.ret_net),
            "mean_capacity_utilisation": float(
                res.rebalances["capacity_utilisation"].mean())
            if not res.rebalances.empty else np.nan,
            "cost_pct_of_gross": (float(res.daily["cost_total"].sum())
                                  / float(res.daily["gross_pnl"].sum())
                                  if res.daily["gross_pnl"].sum() else np.nan),
        })
        print(f"[capacity] AUM ${aum:,.0f}: net Sharpe {rows[-1]['sharpe_net']:+.2f}, "
              f"deployed {rows[-1]['mean_capacity_utilisation']:.0%}")
    tbl = pd.DataFrame(rows).set_index("aum")

    fig, ax = plt.subplots()
    ax.semilogx(tbl.index, tbl["sharpe_net"], "o-", color="#c0392b", label="net Sharpe")
    ax.semilogx(tbl.index, tbl["sharpe_gross"], "o--", color="#7f8c8d",
                label="gross Sharpe")
    ax.axhline(0, color="k", lw=0.8)
    ax.set_xlabel("assumed AUM ($)")
    ax.set_ylabel("Sharpe")
    ax.set_title("Capacity curve")
    ax.legend(fontsize=8)
    ax2 = ax.twinx()
    ax2.semilogx(tbl.index, tbl["mean_capacity_utilisation"] * 100, ":",
                 color="#2980b9", alpha=0.7)
    ax2.set_ylabel("capital actually deployed (%)", color="#2980b9")
    ax2.grid(False)
    path = _save(fig, outdir / filename, tbl)
    return path, tbl


# ---------------------------------------------------------------------------
# 8. Concentrated vs decile
# ---------------------------------------------------------------------------
def concentrated_vs_decile(results: Sequence, outdir: Path,
                           filename: str = "08_concentrated_vs_decile.png"
                           ) -> tuple[Path, pd.DataFrame]:
    """The cost of implementation constraints, as a chart.

    The concentrated book is what gets traded live; the decile book is the
    research ideal.  The Sharpe difference between them is a presentable
    result in its own right -- it is the price of only being able to hold
    twenty names.
    """
    rows = [{
        "config": r.label,
        "universe": r.cfg.universe.name,
        "portfolio": r.cfg.portfolio_label,
        "sharpe_gross": metrics.sharpe(r.ret_gross),
        "sharpe_net": metrics.sharpe(r.ret_net),
        "ann_vol_net": metrics.annualised_vol(r.ret_net),
        "max_drawdown_net": metrics.max_drawdown(r.daily["equity_net"])[0],
    } for r in results]
    tbl = pd.DataFrame(rows).set_index("config")

    fig, ax = plt.subplots()
    x = np.arange(len(tbl))
    w = 0.38
    ax.bar(x - w / 2, tbl["sharpe_gross"], w, label="gross", color="#95a5a6")
    ax.bar(x + w / 2, tbl["sharpe_net"], w, label="net", color="#2c3e50")
    ax.set_xticks(x)
    ax.set_xticklabels([i.replace("_", "\n") for i in tbl.index], fontsize=6.5)
    ax.axhline(0, color="k", lw=0.8)
    ax.set_ylabel("Sharpe")
    ax.set_title("Concentrated vs decile: the cost of implementation constraints")
    ax.legend(fontsize=8)
    path = _save(fig, outdir / filename, tbl)
    return path, tbl


# ---------------------------------------------------------------------------
# 9 & 10. Rolling Sharpe and realised beta
# ---------------------------------------------------------------------------
def rolling_sharpe_plot(results: Sequence, outdir: Path, window: int = 60,
                        filename: str = "09_rolling_sharpe.png") -> Path:
    fig, ax = plt.subplots()
    frames = {}
    for r in results:
        s = metrics.rolling_sharpe(r.ret_net, window)
        ax.plot(s.index, s, lw=1.2, label=r.label)
        frames[r.label] = s
    ax.axhline(0, color="k", lw=0.8)
    ax.set_ylabel(f"rolling {window}-day net Sharpe (annualised)")
    ax.set_title(f"Rolling {window}-day Sharpe — stability, or the lack of it")
    ax.legend(fontsize=7)
    return _save(fig, outdir / filename, pd.DataFrame(frames))


def rolling_beta_plot(results: Sequence, benchmark: pd.Series, outdir: Path,
                      window: int = 60, filename: str = "10_rolling_beta.png") -> Path:
    """Realised beta to SPY.

    This is what licenses the claim that the P&L is attributable to the
    reversal effect rather than to market direction.  A dollar-neutral book is
    not automatically beta-neutral: the long leg is full of names that just
    fell, which tend to be higher beta.
    """
    fig, ax = plt.subplots()
    frames = {}
    for r in results:
        b = metrics.rolling_beta(r.ret_net, benchmark, window)
        ax.plot(b.index, b, lw=1.2, label=f"{r.label} (full-sample "
                                          f"{metrics.beta_to(r.ret_net, benchmark)[0]:+.2f})")
        frames[r.label] = b
    ax.axhline(0, color="k", lw=0.8)
    ax.set_ylabel(f"rolling {window}-day beta to benchmark")
    ax.set_title("Realised beta over time")
    ax.legend(fontsize=7)
    return _save(fig, outdir / filename, pd.DataFrame(frames))


# ---------------------------------------------------------------------------
# Cost attribution (supports the "costs are the result" framing)
# ---------------------------------------------------------------------------
def cost_attribution(results: Sequence, outdir: Path,
                     filename: str = "11_cost_attribution.png"
                     ) -> tuple[Path, pd.DataFrame]:
    rows = []
    for r in results:
        d = r.daily
        base = abs(float(d["gross_pnl"].sum())) or np.nan
        rows.append({
            "config": r.label,
            "commission": float(d["commission"].sum()),
            "spread": float(d["spread"].sum()),
            "impact": float(d["impact"].sum()),
            "borrow": float(d["borrow"].sum()),
            "gross_pnl": float(d["gross_pnl"].sum()),
            "cost_pct_of_abs_gross": float(d["cost_total"].sum()) / base,
        })
    tbl = pd.DataFrame(rows).set_index("config")

    fig, ax = plt.subplots()
    parts = ["commission", "spread", "impact", "borrow"]
    bottom = np.zeros(len(tbl))
    palette = ["#95a5a6", "#c0392b", "#e67e22", "#8e44ad"]
    for p, c in zip(parts, palette):
        ax.bar(range(len(tbl)), tbl[p], bottom=bottom, label=p, color=c)
        bottom += tbl[p].to_numpy()
    ax.plot(range(len(tbl)), tbl["gross_pnl"], "k_", ms=22, mew=2,
            label="gross P&L")
    ax.set_xticks(range(len(tbl)))
    ax.set_xticklabels([i.replace("_", "\n") for i in tbl.index], fontsize=6.5)
    ax.set_ylabel("dollars over the full sample")
    ax.set_title("Where the gross P&L went")
    ax.legend(fontsize=8)
    path = _save(fig, outdir / filename, tbl)
    return path, tbl


# ---------------------------------------------------------------------------
# k sweep
# ---------------------------------------------------------------------------
def k_sweep_plot(summary: pd.DataFrame, outdir: Path,
                 filename: str = "12_k_sweep.png") -> Path:
    """Every value of k, reported -- not the best one, selected.

    The README is explicit that searching over lookback windows to maximise
    Sharpe is the failure mode this project exists to expose, so this plot
    exists to show the whole surface.
    """
    fig, ax = plt.subplots()
    for (uni, port), grp in summary.groupby(["universe", "portfolio"]):
        g = grp.sort_values("k")
        ax.plot(g["k"], g["sharpe_gross"], "o--", alpha=0.5,
                label=f"U{uni} {port} gross")
        ax.plot(g["k"], g["sharpe_net"], "o-", label=f"U{uni} {port} net")
    ax.axhline(0, color="k", lw=0.8)
    ax.set_xlabel("k (lookback and holding period, trading days)")
    ax.set_ylabel("Sharpe")
    ax.set_title("Full k sweep — all values reported")
    ax.legend(fontsize=7, ncol=2)
    return _save(fig, outdir / filename, summary)
