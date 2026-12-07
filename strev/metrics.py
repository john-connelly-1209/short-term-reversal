"""Performance statistics.

Two things here are less standard than the rest and matter for honesty:

**Deflated Sharpe ratio** (Bailey & Lopez de Prado, 2014).  This project tests
five values of ``k``, two weightings, three portfolio configurations, two
signal prices, two skip settings and two universes.  The best raw Sharpe out
of that many trials is a selection statistic, not an estimate.  The deflated
Sharpe reports the probability that the true Sharpe exceeds zero *after*
accounting for the number of trials and for the skew and kurtosis of the
returns, and it is reported beside every raw figure.

**Effective sample size.**  3,000 names times 2,500 days is 7.5M rows and
nowhere near 7.5M independent observations -- small caps all move together on
a given day.  ``effective_sample`` reports the number of *days*, and the
number of non-overlapping k-day periods, and never the row count.  Standard
errors that assume independent stock-days are not produced by this module.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from scipy import stats

TRADING_DAYS = 252
EULER_GAMMA = 0.5772156649015329


# ---------------------------------------------------------------------------
# Basic statistics
# ---------------------------------------------------------------------------
def annualised_return(rets: pd.Series, periods_per_year: int = TRADING_DAYS) -> float:
    r = rets.dropna()
    if r.empty:
        return np.nan
    growth = float(np.prod(1.0 + r.to_numpy()))
    years = len(r) / periods_per_year
    if years <= 0 or growth <= 0:
        return np.nan
    return growth ** (1.0 / years) - 1.0


def annualised_vol(rets: pd.Series, periods_per_year: int = TRADING_DAYS) -> float:
    r = rets.dropna()
    return float(r.std(ddof=1) * np.sqrt(periods_per_year)) if len(r) > 1 else np.nan


def sharpe(rets: pd.Series, periods_per_year: int = TRADING_DAYS,
           rf: float = 0.0) -> float:
    """Annualised Sharpe.  The hurdle for a dollar-neutral book is zero, so
    ``rf`` defaults to zero; the SPY comparison is reported separately."""
    r = rets.dropna() - rf / periods_per_year
    if len(r) < 2 or r.std(ddof=1) == 0:
        return np.nan
    return float(r.mean() / r.std(ddof=1) * np.sqrt(periods_per_year))


def max_drawdown(equity: pd.Series) -> tuple[float, pd.Timestamp | None]:
    e = equity.dropna()
    if e.empty:
        return np.nan, None
    peak = e.cummax()
    dd = e / peak - 1.0
    return float(dd.min()), dd.idxmin()


def hit_rate(x: pd.Series) -> float:
    x = x.dropna()
    x = x[x != 0]
    return float((x > 0).mean()) if len(x) else np.nan


def beta_to(rets: pd.Series, bench: pd.Series) -> tuple[float, float]:
    """OLS beta and R^2 of strategy returns on benchmark returns."""
    df = pd.concat([rets.rename("r"), bench.rename("b")], axis=1).dropna()
    if len(df) < 20 or df["b"].std() == 0:
        return np.nan, np.nan
    slope, _, rval, _, _ = stats.linregress(df["b"], df["r"])
    return float(slope), float(rval ** 2)


def rolling_sharpe(rets: pd.Series, window: int = 60,
                   periods_per_year: int = TRADING_DAYS) -> pd.Series:
    r = rets.dropna()
    mu = r.rolling(window).mean()
    sd = r.rolling(window).std(ddof=1)
    return (mu / sd.replace(0.0, np.nan)) * np.sqrt(periods_per_year)


def rolling_beta(rets: pd.Series, bench: pd.Series, window: int = 60) -> pd.Series:
    df = pd.concat([rets.rename("r"), bench.rename("b")], axis=1).dropna()
    cov = df["r"].rolling(window).cov(df["b"])
    var = df["b"].rolling(window).var()
    return cov / var.replace(0.0, np.nan)


# ---------------------------------------------------------------------------
# Deflated / probabilistic Sharpe
# ---------------------------------------------------------------------------
def probabilistic_sharpe(rets: pd.Series, benchmark_sr: float = 0.0) -> float:
    """P(true Sharpe > benchmark_sr), correcting for skew and kurtosis.

    ``benchmark_sr`` is expressed per observation, matching ``rets``.
    """
    r = rets.dropna().to_numpy()
    n = len(r)
    if n < 20 or r.std(ddof=1) == 0:
        return np.nan
    sr = r.mean() / r.std(ddof=1)
    skew = stats.skew(r, bias=False)
    kurt = stats.kurtosis(r, fisher=False, bias=False)
    denom = np.sqrt(1.0 - skew * sr + ((kurt - 1.0) / 4.0) * sr ** 2)
    if not np.isfinite(denom) or denom <= 0:
        return np.nan
    z = (sr - benchmark_sr) * np.sqrt(n - 1) / denom
    return float(stats.norm.cdf(z))


def expected_max_sharpe(n_trials: int, trial_sharpe_std: float) -> float:
    """E[max Sharpe] over ``n_trials`` independent trials of zero true Sharpe.

    Bailey & Lopez de Prado (2014), eq. for SR_0.  ``trial_sharpe_std`` is the
    cross-trial standard deviation of the observed Sharpes, per observation.
    """
    if n_trials < 2 or not np.isfinite(trial_sharpe_std) or trial_sharpe_std <= 0:
        return 0.0
    z1 = stats.norm.ppf(1.0 - 1.0 / n_trials)
    z2 = stats.norm.ppf(1.0 - 1.0 / (n_trials * np.e))
    return float(trial_sharpe_std * ((1.0 - EULER_GAMMA) * z1 + EULER_GAMMA * z2))


def deflation_note(kind: str) -> str:
    """Why the net-Sharpe deflation is not the informative one here.

    The Bailey / Lopez de Prado correction assumes the trial Sharpes are
    exchangeable draws under a null of no skill, so their dispersion measures
    how far chance alone can carry the best trial.  That holds for the *gross*
    trials, which differ only in lookback, weighting and portfolio breadth.

    It does not hold for the *net* trials.  Their dispersion is dominated by a
    systematic effect rather than by noise: cost drag scales with turnover, so
    a k=1 variant is several Sharpe points below a k=10 variant for reasons
    that have nothing to do with sampling.  Feeding that spread to the formula
    produces an expected-maximum Sharpe above 3, which is not a meaningful
    hurdle -- and it is moot in any case when every net Sharpe is negative.
    """
    return {
        "gross": ("Trials differ only in lookback, weighting and breadth, so "
                  "their dispersion is a reasonable null for selection luck. "
                  "This is the informative deflation."),
        "net": ("Dispersion across net trials is driven by cost drag scaling "
                "with turnover, not by sampling noise, so the implied hurdle "
                "is inflated and uninformative. Moot where every net Sharpe "
                "is already negative."),
    }[kind]


def deflated_sharpe(rets: pd.Series, n_trials: int,
                    trial_sharpes: pd.Series | np.ndarray | None = None,
                    periods_per_year: int = TRADING_DAYS) -> dict:
    """Deflated Sharpe ratio for one strategy out of ``n_trials`` tried.

    ``trial_sharpes`` should be the *annualised* Sharpes of every variant that
    was run; they are converted back to per-observation units internally.  If
    omitted, the cross-trial dispersion falls back to 1/sqrt(T), the sampling
    standard deviation of a single Sharpe estimate.
    """
    r = rets.dropna()
    n = len(r)
    if n < 20:
        return {"deflated_sharpe_prob": np.nan, "sr0_annualised": np.nan,
                "n_trials": n_trials}

    scale = np.sqrt(periods_per_year)
    if trial_sharpes is not None and len(np.asarray(trial_sharpes)) > 1:
        ts = np.asarray(trial_sharpes, dtype="float64")
        ts = ts[np.isfinite(ts)] / scale
        sr_std = float(ts.std(ddof=1)) if len(ts) > 1 else 1.0 / np.sqrt(n)
    else:
        sr_std = 1.0 / np.sqrt(n)

    sr0 = expected_max_sharpe(n_trials, sr_std)
    return {
        "deflated_sharpe_prob": probabilistic_sharpe(r, benchmark_sr=sr0),
        "sr0_annualised": sr0 * scale,
        "n_trials": int(n_trials),
        "trial_sharpe_std_annualised": sr_std * scale,
    }


# ---------------------------------------------------------------------------
# Sample size
# ---------------------------------------------------------------------------
def effective_sample(daily: pd.DataFrame, k: int) -> dict:
    """Honest counts.  Deliberately does not report a stock-day count."""
    n_days = int(len(daily))
    return {
        "n_trading_days": n_days,
        "n_independent_holding_periods": int(np.floor(n_days / max(k, 1))),
        "n_calendar_years": round(n_days / TRADING_DAYS, 2),
        "note": ("Stock-day observations are cross-sectionally correlated; the "
                 "effective sample is closer to the number of days, and "
                 "arguably to the number of distinct market regimes. Standard "
                 "errors assuming independent stock-days are not reported."),
    }


# ---------------------------------------------------------------------------
# Full summary
# ---------------------------------------------------------------------------
def summarise(result, benchmark: pd.Series | None = None,
              n_trials: int = 1, trial_sharpes=None) -> dict:
    """Summary statistics for one :class:`~strev.engine.BacktestResult`."""
    daily = result.daily
    cfg = result.cfg
    rg, rn = result.ret_gross, result.ret_net

    gross_pnl = float(daily["gross_pnl"].sum())
    cost_total = float(daily["cost_total"].sum())

    out = {
        "config": result.label,
        "universe": cfg.universe.name,
        "k": cfg.k,
        "portfolio": cfg.portfolio_label,
        "weighting": cfg.weighting,
        "signal_price": cfg.signal_price,
        "skip_day": cfg.skip_day,
        "costs_enabled": cfg.costs.enabled,
        "start": str(daily.index[0].date()) if len(daily) else None,
        "end": str(daily.index[-1].date()) if len(daily) else None,

        "ann_return_gross": annualised_return(rg),
        "ann_return_net": annualised_return(rn),
        "ann_vol_gross": annualised_vol(rg),
        "ann_vol_net": annualised_vol(rn),
        "sharpe_gross": sharpe(rg),
        "sharpe_net": sharpe(rn),
        "max_drawdown_gross": max_drawdown(daily["equity_gross"])[0],
        "max_drawdown_net": max_drawdown(daily["equity_net"])[0],
        "hit_rate_daily_net": hit_rate(rn),

        "total_gross_pnl": gross_pnl,
        "total_cost": cost_total,
        # Reported against |gross P&L| so the ratio stays interpretable when
        # gross P&L is negative, and alongside the annualised drag, which is
        # the number that actually belongs in a presentation.
        "cost_pct_of_abs_gross": (cost_total / abs(gross_pnl)) if gross_pnl else np.nan,
        "cost_drag_ann_return": (annualised_return(rg) - annualised_return(rn)),
        "commission": float(daily["commission"].sum()),
        "spread": float(daily["spread"].sum()),
        "impact": float(daily["impact"].sum()),
        "borrow": float(daily["borrow"].sum()),

        "mean_gross_leverage": float(daily["leverage"].mean()),
        "mean_dollar_imbalance": float(
            (daily["long_mv"] + daily["short_mv"]).mean()),
        "mean_n_long": float(daily["n_long"].mean()),
        "mean_n_short": float(daily["n_short"].mean()),

        # Disclosures the README requires beside every row: how many names
        # vanished mid-hold and were force-exited under the delisting policy,
        # and whether the run stopped early because the account was ruined.
        "forced_exits_delisting": result.notes.get("forced_exits_delisting"),
        "delist_policy": result.notes.get("delist_policy"),
        "halted_early": result.notes.get("halted_early"),
        "halt_reason": (result.notes.get("halt") or {}).get("reason"),
    }

    # Turnover: traded notional per rebalance relative to gross book.
    if not result.rebalances.empty and daily["gross_mv"].abs().mean() > 0:
        traded = float(daily["turnover_notional"].sum())
        avg_gross = float(daily["gross_mv"].abs().mean())
        years = max(len(daily) / TRADING_DAYS, 1e-9)
        out["annual_turnover_x_gross"] = traded / avg_gross / years
        out["mean_capacity_utilisation"] = float(
            result.rebalances["capacity_utilisation"].mean())

    if not result.positions.empty:
        pos = result.positions
        out["hit_rate_positions"] = hit_rate(pos["gross_pnl"])
        out["hit_rate_positions_net"] = hit_rate(pos["net_pnl_ex_trading"])
        out["mean_hold_days"] = float(pos["hold_days"].mean())
        out["n_positions"] = int(len(pos))
        out["mean_borrow_rate_shorts"] = float(
            pos.loc[pos["side"] == "short", "borrow_rate_annual"].mean())

    if benchmark is not None:
        b, r2 = beta_to(rn, benchmark)
        out["beta_to_benchmark"] = b
        out["r2_to_benchmark"] = r2
        bench = benchmark.reindex(rn.index).dropna()
        out["benchmark_ann_return"] = annualised_return(bench)
        out["excess_ann_return_vs_benchmark"] = (
            out["ann_return_net"] - out["benchmark_ann_return"]
            if np.isfinite(out["ann_return_net"]) else np.nan)

    out.update(deflated_sharpe(rn, n_trials=n_trials, trial_sharpes=trial_sharpes))
    out.update({f"sample_{k}": v for k, v in effective_sample(daily, cfg.k).items()})
    return out


def summary_frame(rows: list[dict]) -> pd.DataFrame:
    df = pd.DataFrame(rows)
    front = ["config", "universe", "k", "portfolio", "weighting", "signal_price",
             "skip_day", "costs_enabled", "sharpe_gross", "sharpe_net",
             "ann_return_gross", "ann_return_net", "deflated_sharpe_prob",
             "max_drawdown_net", "cost_pct_of_abs_gross", "cost_drag_ann_return"]
    cols = [c for c in front if c in df.columns] + [c for c in df.columns if c not in front]
    return df[cols]
