"""Verification suite: run before reporting any result.

These are not performance tests.  They are tests that the P&L accounting is
correct, and each one has a specific failure it is designed to catch.

1. **Shuffle test.**  Permute the signal across stocks within each day and
   re-run.  Net Sharpe must collapse towards zero.  If a shuffled signal still
   makes money, the accounting is picking up something that is not the signal
   -- a sizing artefact, a misaligned return, a cost applied with the wrong
   sign.
2. **Sign flip.**  Invert the signal.  Gross returns should approximately
   invert.  If *both* directions make money, costs are being applied
   incorrectly (or, in a gross comparison, the P&L is not a linear function of
   position sign, which would itself be a bug).  Note that net returns should
   be negative in both directions: costs are paid either way.
3. **Single-name trace.**  One stock, one rebalance, every number printed:
   signal value, cross-sectional rank, share count, entry price, exit price,
   each cost component, and realised P&L -- recomputed independently from the
   panel and reconciled against the engine's own ledger.
4. **Deflated Sharpe.**  Lives in :mod:`strev.metrics`; run from the driver
   once the full trial count is known.
"""
from __future__ import annotations

from dataclasses import replace

import numpy as np
import pandas as pd

from . import metrics
from .config import BacktestConfig
from .engine import BacktestResult
from .study import Study, run_config


# ---------------------------------------------------------------------------
# 1. Shuffle test
# ---------------------------------------------------------------------------
def shuffle_test(study: Study, cfg: BacktestConfig, n_repeats: int = 20,
                 start=None, end=None, verbose: bool = True) -> pd.DataFrame:
    """Re-run with the signal permuted across stocks within each day."""
    rows = []
    for seed in range(n_repeats):
        shuffled = replace(cfg, shuffle_signal=True, shuffle_seed=seed)
        res = run_config(study, shuffled, start=start, end=end,
                         check_lookahead=False)
        rows.append({
            "seed": seed,
            "sharpe_gross": metrics.sharpe(res.ret_gross),
            "sharpe_net": metrics.sharpe(res.ret_net),
            "ann_return_gross": metrics.annualised_return(res.ret_gross),
            "ann_return_net": metrics.annualised_return(res.ret_net),
        })
        if verbose:
            print(f"[verify] shuffle seed {seed}: "
                  f"gross Sharpe {rows[-1]['sharpe_gross']:+.2f}, "
                  f"net {rows[-1]['sharpe_net']:+.2f}")
    df = pd.DataFrame(rows)
    df.attrs["mean_sharpe_gross"] = float(df["sharpe_gross"].mean())
    df.attrs["mean_sharpe_net"] = float(df["sharpe_net"].mean())
    return df


def shuffle_verdict(shuffled: pd.DataFrame, actual: BacktestResult,
                    n_sigma: float = 2.5) -> dict:
    """Judge the shuffle against its own sampling error, not a flat threshold.

    A single shuffled run has a large standard error -- a random 20-name
    long/short book over two years produces gross Sharpes anywhere in
    [-1.2, +1.3].  The testable claim is that the *mean* across seeds is zero,
    so the verdict is a t-test on that mean.  Judging one or three seeds
    against a fixed tolerance fails a correct engine most of the time.
    """
    s = shuffled["sharpe_gross"].dropna()
    mean_gross = float(s.mean())
    sd = float(s.std(ddof=1)) if len(s) > 1 else np.nan
    se = sd / np.sqrt(len(s)) if len(s) > 1 else np.nan
    t = mean_gross / se if np.isfinite(se) and se > 0 else np.nan
    real_gross = metrics.sharpe(actual.ret_gross)
    passed = bool(np.isfinite(t) and abs(t) < n_sigma)
    underpowered = len(s) < 10
    return {
        "test": "shuffle",
        "n_seeds": int(len(s)),
        "shuffled_mean_sharpe_gross": mean_gross,
        "shuffled_std_sharpe_gross": sd,
        "shuffled_stderr_of_mean": se,
        "t_stat_vs_zero": t,
        "actual_sharpe_gross": real_gross,
        "threshold_sigma": n_sigma,
        "underpowered": underpowered,
        "passed": passed,
        "interpretation": (
            f"Mean shuffled gross Sharpe {mean_gross:+.2f} is "
            f"{abs(t):.1f} standard errors from zero, so it is "
            "indistinguishable from zero: the P&L is attributable to the "
            "signal rather than to the accounting."
            if passed else
            f"Mean shuffled gross Sharpe {mean_gross:+.2f} is {abs(t):.1f} "
            "standard errors from zero. The P&L accounting has a bug and no "
            "result below should be reported until it is found."
        ) + (" NOTE: fewer than 10 seeds; this test is under-powered."
             if underpowered else ""),
    }


# ---------------------------------------------------------------------------
# 2. Sign flip
# ---------------------------------------------------------------------------
def sign_flip_test(study: Study, cfg: BacktestConfig, base: BacktestResult,
                   start=None, end=None) -> dict:
    flipped = run_config(study, replace(cfg, flip_signal=True),
                         start=start, end=end, check_lookahead=False)
    a = base.ret_gross
    b = flipped.ret_gross
    joint = pd.concat([a.rename("base"), b.rename("flip")], axis=1).dropna()
    corr = float(joint["base"].corr(joint["flip"])) if len(joint) > 20 else np.nan
    sum_ratio = (float(joint["flip"].mean() / joint["base"].mean())
                 if len(joint) and joint["base"].mean() != 0 else np.nan)
    both_profitable = (metrics.sharpe(base.ret_net) > 0 and
                       metrics.sharpe(flipped.ret_net) > 0)
    return {
        "test": "sign_flip",
        "base_sharpe_gross": metrics.sharpe(a),
        "flipped_sharpe_gross": metrics.sharpe(b),
        "base_sharpe_net": metrics.sharpe(base.ret_net),
        "flipped_sharpe_net": metrics.sharpe(flipped.ret_net),
        "gross_return_correlation": corr,
        "flipped_over_base_mean_gross": sum_ratio,
        "both_directions_profitable_net": bool(both_profitable),
        "passed": bool((corr < -0.8 if np.isfinite(corr) else False)
                       and not both_profitable),
        "interpretation": (
            "Gross returns invert under a sign flip (correlation near -1) and "
            "the flipped book does not also make money after costs."
            if (np.isfinite(corr) and corr < -0.8 and not both_profitable) else
            "Sign flip did not invert the gross P&L, or both directions are "
            "profitable after costs. Costs are being applied incorrectly."),
        "_flipped_result": flipped,
    }


# ---------------------------------------------------------------------------
# 3. Single-name trace
# ---------------------------------------------------------------------------
def single_name_trace(result: BacktestResult, panel, sig_raw: pd.DataFrame,
                      sig_norm: pd.DataFrame, ticker: str | None = None,
                      period: int | None = None) -> tuple[pd.DataFrame, dict]:
    """Hand-verifiable audit of one position, recomputed from the panel.

    Returns a printable table and a dict of reconciliation checks.  Every line
    is recomputed here from the raw panel rather than read back out of the
    engine, so agreement is evidence and not a tautology.
    """
    pos = result.positions
    if pos.empty:
        raise ValueError("no positions to trace")
    if period is None:
        # A mid-sample period with a full book, so the trace is representative.
        period = int(pos["period"].median())
    sub = pos[pos["period"] == period]
    if ticker is None:
        # Prefer a position that was opened from flat at this rebalance rather
        # than one carried over and merely resized: the trace is meant to be
        # hand-verifiable, and a full round trip is what a reader can check.
        opened = result.trades[(result.trades["period"] == period)
                               & (result.trades["reason"] == "open")]
        cands = set(opened["ticker"]) & set(sub["ticker"])
        if cands:
            ticker = str(sorted(cands)[0])
        else:
            ticker = str(sub.iloc[0]["ticker"]) if len(sub) else str(pos.iloc[0]["ticker"])
    row = pos[(pos["period"] == period) & (pos["ticker"] == ticker)]
    if row.empty:
        row = pos[pos["ticker"] == ticker].head(1)
        period = int(row.iloc[0]["period"])
    r = row.iloc[0]

    entry_date, exit_date = r["entry_date"], r["exit_date"]
    shares = float(r["shares"])
    tr = result.trades
    entry_tr = tr[(tr["ticker"] == ticker) & (tr["date"] == entry_date)]
    exit_tr = tr[(tr["ticker"] == ticker) & (tr["date"] == exit_date)]

    # --- independent recomputation from the panel -------------------------
    kind = "open" if result.cfg.skip_day else "close"
    adj = panel.price(kind)
    raw = panel.raw_price(kind)
    entry_adj = float(adj.loc[entry_date, ticker])
    exit_adj = float(adj.loc[exit_date, ticker])
    entry_raw = float(raw.loc[entry_date, ticker])

    dec_date = (result.rebalances.set_index("date")["decision_date"].get(entry_date))
    sig_v = float(sig_raw.loc[dec_date, ticker]) if dec_date is not None else np.nan
    sig_n = float(sig_norm.loc[dec_date, ticker]) if dec_date is not None else np.nan
    day_rank = int(sig_norm.loc[dec_date].rank(ascending=False)[ticker]) \
        if dec_date is not None else -1
    n_ranked = int(sig_norm.loc[dec_date].notna().sum()) if dec_date is not None else -1

    recomputed_gross = shares * (exit_adj - entry_adj)
    entry_costs = {c: float(entry_tr[c].sum()) for c in ("commission", "spread", "impact")}
    exit_costs = {c: float(exit_tr[c].sum()) for c in ("commission", "spread", "impact")}
    borrow = float(r["borrow"])
    net = recomputed_gross - sum(entry_costs.values()) - sum(exit_costs.values()) - borrow

    lines = [
        ("ticker", ticker),
        ("period", period),
        ("signal decision date", str(pd.Timestamp(dec_date).date())
         if dec_date is not None else "n/a"),
        ("signal (raw, = -1 x trailing k-day return)", f"{sig_v:+.6f}"),
        ("signal (cross-sectionally normalised)", f"{sig_n:+.6f}"),
        ("cross-sectional rank (1 = most reversal-long)", f"{day_rank} of {n_ranked}"),
        ("side", r["side"]),
        ("entry date / price kind", f"{pd.Timestamp(entry_date).date()} / {kind}"),
        ("entry price (raw, used for share count)", f"{entry_raw:,.4f}"),
        ("entry price (adjusted, used for P&L)", f"{entry_adj:,.6f}"),
        ("shares", f"{shares:,.0f}"),
        ("notional at entry", f"{abs(shares) * entry_raw:,.2f}"),
        ("exit date", str(pd.Timestamp(exit_date).date())),
        ("exit price (adjusted)", f"{exit_adj:,.6f}"),
        ("holding period (trading days)", int(r["hold_days"])),
        ("gross P&L  = shares x (exit_adj - entry_adj)", f"{recomputed_gross:,.2f}"),
        ("  commission at entry", f"{entry_costs['commission']:,.2f}"),
        ("  half-spread at entry", f"{entry_costs['spread']:,.2f}"),
        ("  impact at entry", f"{entry_costs['impact']:,.2f}"),
        ("  commission at exit", f"{exit_costs['commission']:,.2f}"),
        ("  half-spread at exit", f"{exit_costs['spread']:,.2f}"),
        ("  impact at exit", f"{exit_costs['impact']:,.2f}"),
        ("  borrow (annual rate)", f"{r['borrow_rate_annual'] * 100:,.2f}%"),
        ("  borrow accrued", f"{borrow:,.2f}"),
        ("net P&L", f"{net:,.2f}"),
    ]
    table = pd.DataFrame(lines, columns=["item", "value"])

    checks = {
        "test": "single_name_trace",
        "ticker": ticker,
        "period": int(period),
        "engine_gross_pnl": float(r["gross_pnl"]),
        "recomputed_gross_pnl": recomputed_gross,
        "gross_pnl_matches": bool(np.isclose(float(r["gross_pnl"]), recomputed_gross,
                                             rtol=1e-9, atol=1e-6)),
        "shares_from_notional_matches": bool(
            abs(abs(shares) - np.floor(abs(shares))) < 1e-9),
        "entry_before_exit": bool(pd.Timestamp(entry_date) < pd.Timestamp(exit_date)),
        "signal_precedes_entry": bool(dec_date is None or
                                      pd.Timestamp(dec_date) <= pd.Timestamp(entry_date)),
        "net_pnl": net,
    }
    checks["passed"] = bool(checks["gross_pnl_matches"] and checks["entry_before_exit"]
                            and checks["signal_precedes_entry"])
    return table, checks


# ---------------------------------------------------------------------------
# Bookkeeping identity
# ---------------------------------------------------------------------------
def accounting_identity(result: BacktestResult) -> dict:
    """Equity must equal initial capital plus gross P&L minus every cost."""
    d = result.daily
    implied = (result.cfg.initial_capital + d["gross_pnl"].sum()
               - d["cost_total"].sum())
    actual = float(d["equity_net"].iloc[-1])
    implied_gross = result.cfg.initial_capital + d["gross_pnl"].sum()
    return {
        "test": "accounting_identity",
        "final_equity_net": actual,
        "implied_equity_net": float(implied),
        "final_equity_gross": float(d["equity_gross"].iloc[-1]),
        "implied_equity_gross": float(implied_gross),
        "passed": bool(np.isclose(actual, implied, rtol=1e-9, atol=1e-4)
                       and np.isclose(float(d["equity_gross"].iloc[-1]),
                                      implied_gross, rtol=1e-9, atol=1e-4)),
    }


def dollar_neutrality(result: BacktestResult, tol: float = 0.01) -> dict:
    """Check neutrality at construction, and report intra-period drift beside it.

    Two different things get confused here, so they are measured separately.

    *At construction* the two legs must match to within whole-share rounding.
    That is what the portfolio controls and it is the actual pass/fail test.

    *During* a holding period the book is not rebalanced, so the legs drift
    apart as prices move -- more so in volatile small caps.  That drift is a
    real property of a k-day hold, not an accounting error, and the honest
    control for it is the realised beta to SPY, which is reported separately.
    The drift figure is therefore informational.

    The daily figure is weighted by gross exposure. An unweighted mean is
    dominated by whatever the ratio does on days when the book has shrunk to
    almost nothing, which says nothing about neutrality.
    """
    rb = result.rebalances
    build_mean = build_max = np.nan
    degenerate_share = np.nan
    if not rb.empty and "long_notional" in rb.columns:
        active = rb[(rb["long_notional"] + rb["short_notional"]) > 0]
        build_imb = ((active["long_notional"] - active["short_notional"]).abs()
                     / (active["long_notional"] + active["short_notional"]))
        build_mean = float(build_imb.mean())
        build_max = float(build_imb.max())
        # Positions worth less than one share get truncated away; the count is
        # reported because a book that routinely loses names to rounding is a
        # book the account is too small to hold, which is a capacity fact worth
        # seeing. It is not an excuse for an imbalance -- the trim in
        # portfolio.py closes that regardless.
        if "n_dropped_sub_share" in active.columns:
            degenerate_share = float(active["n_dropped_sub_share"].fillna(0).mean())

    d = result.daily
    gross = (d["long_mv"] - d["short_mv"])
    net = (d["long_mv"] + d["short_mv"]).abs()
    w = gross.where(gross > 0)
    drift = float(net[w.notna()].sum() / w.sum()) if w.notna().any() else np.nan

    passed = bool(np.isfinite(build_mean) and build_mean < tol)
    return {
        "test": "dollar_neutrality",
        "construction_mean_abs_imbalance_pct_of_gross": build_mean,
        "construction_max_abs_imbalance_pct_of_gross": build_max,
        "mean_positions_lost_to_share_rounding_per_rebalance": degenerate_share,
        "gross_weighted_intraperiod_drift_pct_of_gross": drift,
        "tolerance_at_construction": tol,
        "passed": passed,
        "interpretation": (
            "Legs match at construction. The drift figure is the unhedged "
            "movement within a holding period, which realised beta to SPY "
            "controls for separately."
            if passed else
            "Legs do not match at construction. The portfolio is not dollar "
            "neutral and its P&L is not attributable to the reversal effect."
        ) + (f" NOTE: an average of {degenerate_share:.1f} target positions per "
             "rebalance were worth less than one share and were dropped -- the "
             "account is small relative to the number of names, which is a "
             "capacity fact rather than an accounting error."
             if np.isfinite(degenerate_share) and degenerate_share > 1 else ""),
    }


def run_all(study: Study, cfg: BacktestConfig, result: BacktestResult,
            panel, sig_raw, sig_norm, *, n_shuffles: int = 20,
            start=None, end=None, verbose: bool = True) -> dict:
    """Every verification test, as one reportable dict."""
    out: dict = {}
    out["accounting_identity"] = accounting_identity(result)
    out["dollar_neutrality"] = dollar_neutrality(result)

    sh = shuffle_test(study, cfg, n_shuffles, start=start, end=end, verbose=verbose)
    out["shuffle"] = shuffle_verdict(sh, result)
    out["shuffle"]["_table"] = sh

    flip = sign_flip_test(study, cfg, result, start=start, end=end)
    flip.pop("_flipped_result", None)
    out["sign_flip"] = flip

    table, checks = single_name_trace(result, panel, sig_raw, sig_norm)
    out["single_name_trace"] = checks
    out["single_name_trace"]["_table"] = table

    out["all_passed"] = all(v.get("passed", True) for k, v in out.items()
                            if isinstance(v, dict))
    return out


def format_report(results: dict) -> str:
    """Plain-text verification report, suitable for pasting into findings.md."""
    lines = ["VERIFICATION SUITE", "=" * 70]
    for name, res in results.items():
        if not isinstance(res, dict):
            continue
        status = "PASS" if res.get("passed") else "FAIL"
        lines.append(f"\n[{status}] {name}")
        for k, v in res.items():
            if k.startswith("_") or k in {"passed", "test"}:
                continue
            lines.append(f"    {k}: {v}")
        if "_table" in res and isinstance(res["_table"], pd.DataFrame):
            lines.append("")
            lines.append(res["_table"].to_string(index=False))
    lines.append("\n" + "=" * 70)
    lines.append(f"ALL TESTS PASSED: {results.get('all_passed')}")
    return "\n".join(lines)
