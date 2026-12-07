"""Path analysis: maximum favorable and adverse excursion.

Purpose: determine empirically **when** reversal resolves, so that the choice
of ``k`` is justified by the data rather than by whichever value backtested
best.  Median MFE by day-since-entry is the plot that answers it; where it
plateaus is the empirically justified holding period.

Three rules from the README are enforced here:

* **Report the full distribution.**  MFE is heavily right-skewed -- the mean
  is pulled around by a handful of enormous reversions and is not a sensible
  basis for a threshold.  Every output is quantiles.
* **Subsample only.**  200-500 spike events characterise the path
  distribution.  There is no intraday pipeline for the full universe here, on
  purpose.
* **With daily bars you cannot know whether the high or the low came first.**
  When a target and a stop are both evaluated on daily data,
  :func:`evaluate_take_profit` assumes the *adverse* one filled first.  Any
  other assumption fabricates alpha.

Intraday bars come from Alpaca's free tier (``APCA_API_KEY_ID`` and
``APCA_API_SECRET_KEY`` in the environment).  Without keys the module falls
back to daily high/low bars and says so in every result it returns.
"""
from __future__ import annotations

import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Sequence

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import requests

from .data import DATA_DIR, Panel

ALPACA_DATA_URL = "https://data.alpaca.markets/v2/stocks/bars"
INTRADAY_CACHE = DATA_DIR / "intraday"


class AlpacaAuthError(RuntimeError):
    """Alpaca rejected the credentials.

    Distinguished from a per-ticker failure because it is not per-ticker: the
    next 299 events will fail the same way.  Raising lets the study fall back
    to daily bars at once instead of spending several minutes proving the same
    401 three hundred times.
    """


# ---------------------------------------------------------------------------
# Event selection
# ---------------------------------------------------------------------------
def sample_events(result, n: int = 300, seed: int = 0) -> pd.DataFrame:
    """Sample positions actually taken by the strategy.

    Sampling from realised positions rather than from all large movers keeps
    the path study on the same population the backtest trades.
    """
    pos = result.positions
    if pos.empty:
        raise ValueError("no positions to sample")
    rng = np.random.default_rng(seed)
    n = min(n, len(pos))
    idx = rng.choice(len(pos), size=n, replace=False)
    ev = pos.iloc[np.sort(idx)][
        ["ticker", "side", "entry_date", "exit_date", "entry_px_adj",
         "signal_raw", "period"]].reset_index(drop=True)
    ev["entry_date"] = pd.to_datetime(ev["entry_date"])
    ev["exit_date"] = pd.to_datetime(ev["exit_date"])
    return ev


# ---------------------------------------------------------------------------
# Intraday bars (Alpaca)
# ---------------------------------------------------------------------------
def alpaca_credentials() -> Optional[tuple[str, str]]:
    key = os.environ.get("APCA_API_KEY_ID") or os.environ.get("ALPACA_API_KEY_ID")
    sec = os.environ.get("APCA_API_SECRET_KEY") or os.environ.get("ALPACA_API_SECRET_KEY")
    return (key, sec) if key and sec else None


def fetch_intraday(ticker: str, start: pd.Timestamp, end: pd.Timestamp,
                   timeframe: str = "15Min", feed: str = "iex",
                   creds: Optional[tuple[str, str]] = None) -> Optional[pd.DataFrame]:
    """Cached Alpaca bars for one ticker over one window.  None if unavailable."""
    creds = creds or alpaca_credentials()
    if creds is None:
        return None
    INTRADAY_CACHE.mkdir(parents=True, exist_ok=True)
    tag = f"{ticker}_{start.date()}_{end.date()}_{timeframe}.parquet"
    cache = INTRADAY_CACHE / tag.replace("/", "_")
    if cache.exists():
        return pd.read_parquet(cache)

    params = {
        "symbols": ticker, "timeframe": timeframe, "feed": feed, "limit": 10000,
        "start": start.strftime("%Y-%m-%dT00:00:00Z"),
        "end": end.strftime("%Y-%m-%dT23:59:59Z"),
    }
    headers = {"APCA-API-KEY-ID": creds[0], "APCA-API-SECRET-KEY": creds[1]}
    rows: list[dict] = []
    page = None
    for _ in range(20):
        if page:
            params["page_token"] = page
        try:
            r = requests.get(ALPACA_DATA_URL, params=params, headers=headers, timeout=30)
            if r.status_code == 429:
                time.sleep(2)
                continue
            # 401/403 is the credentials, not this ticker.  Retrying it 300
            # times produces 300 identical failures and a long wait before the
            # daily-bar fallback; say so once and give up on intraday.
            if r.status_code in (401, 403):
                raise AlpacaAuthError(
                    f"Alpaca rejected the credentials (HTTP {r.status_code}). "
                    "Check APCA_API_KEY_ID and APCA_API_SECRET_KEY.")
            r.raise_for_status()
            payload = r.json()
        except AlpacaAuthError:
            raise
        except Exception as exc:
            print(f"[mfe] Alpaca request failed for {ticker}: {exc}")
            return None
        rows.extend(payload.get("bars", {}).get(ticker, []) or [])
        page = payload.get("next_page_token")
        if not page:
            break
    if not rows:
        return None
    df = pd.DataFrame(rows)
    df["t"] = pd.to_datetime(df["t"], utc=True).dt.tz_convert("America/New_York")
    df = df.rename(columns={"o": "open", "h": "high", "l": "low",
                            "c": "close", "v": "volume"})
    df = df[["t", "open", "high", "low", "close", "volume"]].set_index("t").sort_index()
    df.to_parquet(cache)
    return df


# ---------------------------------------------------------------------------
# Excursions
# ---------------------------------------------------------------------------
@dataclass
class ExcursionStudy:
    per_event: pd.DataFrame       # one row per (event, day since entry)
    summary: pd.DataFrame         # quantiles by day since entry
    source: str                   # "intraday_15min" or "daily_bars"
    notes: dict


def _side_sign(side: str) -> float:
    return 1.0 if side == "long" else -1.0


def excursions_from_daily(events: pd.DataFrame, panel: Panel,
                          horizon: int = 10) -> pd.DataFrame:
    """MFE/MAE per day since entry from daily high/low bars.

    Adjusted highs and lows are used so that a split inside the window does
    not register as a 900% favorable excursion.
    """
    dates = panel.dates
    highs, lows, closes = panel.adj_high, panel.adj_low, panel.adj_close
    rows = []
    for _, e in events.iterrows():
        tk = e["ticker"]
        if tk not in panel.tickers:
            continue
        try:
            i0 = dates.get_loc(pd.Timestamp(e["entry_date"]))
        except KeyError:
            continue
        sign = _side_sign(e["side"])
        entry_px = float(e["entry_px_adj"])
        if not np.isfinite(entry_px) or entry_px <= 0:
            continue

        best, worst = -np.inf, np.inf
        for d in range(0, horizon + 1):
            i = i0 + d
            if i >= len(dates):
                break
            high = float(highs.iloc[i][tk])
            low = float(lows.iloc[i][tk])
            close = float(closes.iloc[i][tk])
            if not np.isfinite(close):
                continue
            if not (np.isfinite(high) and np.isfinite(low)):
                high = low = close

            # Favorable is up for a long and down for a short; ``sign`` on the
            # price difference handles both without a branch on the excursion.
            fav_px, adv_px = (high, low) if sign > 0 else (low, high)
            best = max(best, sign * (fav_px - entry_px) / entry_px)
            worst = min(worst, sign * (adv_px - entry_px) / entry_px)
            rows.append({
                "ticker": tk, "side": e["side"], "entry_date": e["entry_date"],
                "day": d, "mfe": best, "mae": worst,
                "close_return": sign * (close - entry_px) / entry_px,
            })
    return pd.DataFrame(rows)


def excursions_from_intraday(events: pd.DataFrame, horizon: int = 10,
                             timeframe: str = "15Min",
                             max_events: int = 500) -> pd.DataFrame:
    """MFE/MAE per day since entry from intraday bars."""
    creds = alpaca_credentials()
    if creds is None:
        return pd.DataFrame()
    rows = []
    for n, (_, e) in enumerate(events.iterrows()):
        if n >= max_events:
            break
        start = pd.Timestamp(e["entry_date"])
        end = start + pd.Timedelta(days=horizon * 2 + 5)
        try:
            bars = fetch_intraday(e["ticker"], start, end, timeframe, creds=creds)
        except AlpacaAuthError as exc:
            print(f"[mfe] {exc} Abandoning intraday after {n} events.")
            return pd.DataFrame()
        if bars is None or bars.empty:
            continue
        sign = _side_sign(e["side"])
        entry_px = float(e["entry_px_adj"])
        day_index = sorted({d.date() for d in bars.index})
        best, worst = -np.inf, np.inf
        for d, day in enumerate(day_index[:horizon + 1]):
            chunk = bars[[ts.date() == day for ts in bars.index]]
            if chunk.empty:
                continue
            hi, lo = float(chunk["high"].max()), float(chunk["low"].min())
            fav = sign * ((hi if sign > 0 else lo) - entry_px) / entry_px
            adv = sign * ((lo if sign > 0 else hi) - entry_px) / entry_px
            best, worst = max(best, fav), min(worst, adv)
            rows.append({
                "ticker": e["ticker"], "side": e["side"],
                "entry_date": e["entry_date"], "day": d,
                "mfe": best, "mae": worst,
                "close_return": sign * (float(chunk["close"].iloc[-1]) - entry_px) / entry_px,
            })
        if n and n % 50 == 0:
            print(f"[mfe] {n}/{min(len(events), max_events)} events fetched")
    return pd.DataFrame(rows)


def summarise_excursions(per_event: pd.DataFrame) -> pd.DataFrame:
    """Quantiles by day since entry.  Never the mean, by design."""
    qs = [0.10, 0.25, 0.50, 0.75, 0.90]
    grp = per_event.groupby("day")
    out = pd.DataFrame({
        **{f"mfe_q{int(q * 100)}": grp["mfe"].quantile(q) for q in qs},
        **{f"mae_q{int(q * 100)}": grp["mae"].quantile(q) for q in qs},
        "median_close_return": grp["close_return"].median(),
        "n_events": grp.size(),
    })
    # The mean is reported once, beside the median, purely to show the skew.
    out["mfe_mean_for_contrast"] = grp["mfe"].mean()
    out["mfe_skew_ratio_mean_over_median"] = (
        out["mfe_mean_for_contrast"] / out["mfe_q50"].replace(0.0, np.nan))
    return out


def run_study(result, panel: Panel, outdir: Path, n_events: int = 300,
              horizon: int = 10, seed: int = 0) -> ExcursionStudy:
    """Full MFE study, intraday where possible and daily bars otherwise."""
    events = sample_events(result, n_events, seed)
    per_event = excursions_from_intraday(events, horizon)
    source = "intraday_15min"
    if per_event.empty:
        print("[mfe] no Alpaca credentials or no intraday data; "
              "falling back to daily high/low bars")
        per_event = excursions_from_daily(events, panel, horizon)
        source = "daily_bars"
    if per_event.empty:
        raise RuntimeError("no excursion data could be computed")

    summary = summarise_excursions(per_event)
    plateau = plateau_day(summary)
    notes = {
        "source": source,
        "n_events_sampled": int(len(events)),
        "n_events_with_data": int(per_event["ticker"].nunique()),
        "horizon_days": horizon,
        "plateau_day_median_mfe": plateau,
        "caveat": ("MFE is right-skewed; quantiles are reported and the mean is "
                   "shown only for contrast. With daily bars the intra-day "
                   "ordering of the high and the low is unknown."),
    }
    _plot(summary, outdir, source, plateau)
    outdir.mkdir(parents=True, exist_ok=True)
    per_event.to_csv(outdir / "07_mfe_per_event.csv", index=False)
    summary.to_csv(outdir / "07_mfe_summary.csv")
    return ExcursionStudy(per_event=per_event, summary=summary,
                          source=source, notes=notes)


def plateau_day(summary: pd.DataFrame, tol: float = 0.10) -> Optional[int]:
    """First day at which median MFE stops growing by more than ``tol``.

    This is the empirically justified ``k``: past it, waiting longer buys
    almost no additional favorable excursion but keeps paying borrow.
    """
    med = summary["mfe_q50"].dropna()
    if len(med) < 3:
        return None
    for d in med.index[1:]:
        prev = med.loc[d - 1] if (d - 1) in med.index else np.nan
        if np.isfinite(prev) and prev > 0 and (med.loc[d] - prev) / prev < tol:
            return int(d)
    return int(med.index[-1])


def _plot(summary: pd.DataFrame, outdir: Path, source: str,
          plateau: Optional[int]) -> Path:
    outdir.mkdir(parents=True, exist_ok=True)
    fig, ax = plt.subplots()
    d = summary.index
    ax.fill_between(d, summary["mfe_q25"] * 100, summary["mfe_q75"] * 100,
                    alpha=0.2, color="#27ae60", label="MFE interquartile range")
    ax.plot(d, summary["mfe_q50"] * 100, "o-", color="#27ae60", label="median MFE")
    ax.plot(d, summary["mfe_q90"] * 100, ":", color="#27ae60", label="MFE 90th pct")
    ax.plot(d, summary["mae_q50"] * 100, "o-", color="#c0392b", label="median MAE")
    ax.plot(d, summary["median_close_return"] * 100, "--", color="#2c3e50",
            label="median close-to-close return")
    if plateau is not None:
        ax.axvline(plateau, color="k", lw=1.0, ls="-.", alpha=0.6)
        ax.annotate(f"median MFE plateaus at day {plateau}", xy=(plateau, 0),
                    xytext=(5, 8), textcoords="offset points", fontsize=8)
    ax.axhline(0, color="k", lw=0.8)
    ax.set_xlabel("trading days since entry")
    ax.set_ylabel("excursion (%)")
    ax.set_title(f"Maximum favorable / adverse excursion ({source})")
    ax.legend(fontsize=8)
    fig.tight_layout()
    path = outdir / "07_mfe_by_day.png"
    fig.savefig(path, bbox_inches="tight")
    plt.close(fig)
    print(f"[plot] {path.name}")
    return path


# ---------------------------------------------------------------------------
# Optional take-profit variant
# ---------------------------------------------------------------------------
def fit_take_profit(train_per_event: pd.DataFrame, quantile: float = 0.60,
                    at_day: Optional[int] = None) -> float:
    """Fit the take-profit threshold as a *quantile* of the MFE distribution.

    Never a fraction of the mean: MFE is right-skewed and the mean is set by a
    few enormous reversions that a threshold will never capture.  Fitted on
    the training block only.
    """
    df = train_per_event
    if at_day is not None:
        df = df[df["day"] == at_day]
    return float(df["mfe"].quantile(quantile))


def evaluate_take_profit(test_per_event: pd.DataFrame, threshold: float,
                         stop: Optional[float] = None,
                         baseline_day: int = 5) -> dict:
    """Apply a fitted threshold untouched to the test block.

    Daily bars cannot tell whether the high or the low came first, so when a
    stop is also specified this assumes the **adverse** level filled first on
    any day where both were touched.  Reported as a variant against the
    fixed-horizon baseline, never bundled into it.
    """
    out_rows = []
    for (tk, entry, side), grp in test_per_event.groupby(
            ["ticker", "entry_date", "side"], sort=False):
        grp = grp.sort_values("day")
        realised = np.nan
        exit_day = baseline_day
        for _, r in grp.iterrows():
            if stop is not None and r["mae"] <= stop:
                realised = stop                     # adverse assumed first
                exit_day = int(r["day"])
                break
            if r["mfe"] >= threshold:
                realised = threshold
                exit_day = int(r["day"])
                break
        if not np.isfinite(realised):
            tail = grp[grp["day"] == baseline_day]
            realised = float(tail["close_return"].iloc[0]) if len(tail) else \
                float(grp["close_return"].iloc[-1])
            exit_day = int(grp["day"].iloc[-1])
        base_row = grp[grp["day"] == baseline_day]
        baseline = float(base_row["close_return"].iloc[0]) if len(base_row) else \
            float(grp["close_return"].iloc[-1])
        out_rows.append({"ticker": tk, "entry_date": entry, "side": side,
                         "variant_return": realised, "baseline_return": baseline,
                         "exit_day": exit_day})
    df = pd.DataFrame(out_rows)
    if df.empty:
        return {"n": 0}
    return {
        "n": int(len(df)),
        "threshold": threshold,
        "stop": stop,
        "variant_mean_return": float(df["variant_return"].mean()),
        "variant_median_return": float(df["variant_return"].median()),
        "baseline_mean_return": float(df["baseline_return"].mean()),
        "baseline_median_return": float(df["baseline_return"].median()),
        "variant_minus_baseline_mean": float(
            (df["variant_return"] - df["baseline_return"]).mean()),
        "mean_exit_day": float(df["exit_day"].mean()),
        "assumption": ("On days where both the stop and the target were "
                       "touched, the adverse level is assumed to have filled "
                       "first. Any other assumption fabricates alpha."),
        "structural_note": ("Stops are structurally hostile to mean reversion: "
                            "a stop-loss exits precisely when the signal is "
                            "strongest. Expect a stop to reduce performance."),
        "_per_event": df,
    }
