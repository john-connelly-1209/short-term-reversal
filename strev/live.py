"""Live track: trade logging and the live-vs-backtest reconciliation.

The comparison this module produces is the central finding of the project.
The competition platform charges no borrow fee and no realistic spread; the
backtest models both.  Therefore:

* **live vs backtest-costs-OFF** is a *validation* check.  These two should
  track closely.  If they do not, the execution assumptions are wrong and
  nothing else here may be concluded until they are reconciled.
* **costs-OFF vs costs-ON** is the *friction estimate* -- a direct empirical
  measurement of the limits-to-arbitrage argument.

``live_log.csv`` must be written at entry time, starting on day one of the
competition.  It cannot be reconstructed afterwards, and in particular the
signal value at entry cannot: without it, week-15 attribution is impossible
and attribution is the core of the presentation.
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Optional, Sequence

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from . import data as data_mod
from . import metrics

ROOT = Path(__file__).resolve().parent.parent
LIVE_LOG = ROOT / "live_log.csv"
EXIT_LOG = ROOT / "live_exits.csv"

ENTRY_COLUMNS = [
    "timestamp", "ticker", "side", "shares", "entry_price", "signal_value",
    "signal_rank", "universe", "k_used", "intended_exit_date", "notes",
]

EXIT_COLUMNS = [
    "timestamp", "ticker", "side", "shares", "exit_price", "entry_timestamp",
    "reason", "notes",
]


# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
def init_logs(entry_path: Path = LIVE_LOG, exit_path: Path = EXIT_LOG,
              overwrite: bool = False) -> tuple[Path, Path]:
    """Create the two log files with headers if they do not already exist."""
    for path, cols in ((entry_path, ENTRY_COLUMNS), (exit_path, EXIT_COLUMNS)):
        if path.exists() and not overwrite:
            continue
        pd.DataFrame(columns=cols).to_csv(path, index=False)
        print(f"[live] created {path.name}")
    return entry_path, exit_path


def log_entry(ticker: str, side: str, shares: float, entry_price: float,
              signal_value: float, signal_rank: int, universe: str, k_used: int,
              intended_exit_date: str, notes: str = "",
              timestamp: Optional[str] = None, path: Path = LIVE_LOG) -> dict:
    """Append one entry row.  Call this *at the moment of the fill*.

    ``timestamp`` must be the actual execution time, not the close: trades are
    manual and intraday, and the costs-off reconciliation fails for reasons
    unrelated to the hypothesis if fill assumptions do not match.
    """
    if side not in {"long", "short"}:
        raise ValueError("side must be 'long' or 'short'")
    if signal_value is None or not np.isfinite(signal_value):
        raise ValueError("signal_value at entry is required -- week-15 "
                         "attribution cannot be reconstructed without it")
    row = {
        "timestamp": timestamp or datetime.now().isoformat(timespec="seconds"),
        "ticker": ticker.upper(), "side": side, "shares": float(shares),
        "entry_price": float(entry_price), "signal_value": float(signal_value),
        "signal_rank": int(signal_rank), "universe": universe,
        "k_used": int(k_used), "intended_exit_date": str(intended_exit_date),
        "notes": notes,
    }
    init_logs(path, EXIT_LOG)
    pd.DataFrame([row])[ENTRY_COLUMNS].to_csv(path, mode="a", header=False, index=False)
    return row


def log_exit(ticker: str, side: str, shares: float, exit_price: float,
             entry_timestamp: str, reason: str, notes: str = "",
             timestamp: Optional[str] = None, path: Path = EXIT_LOG) -> dict:
    row = {
        "timestamp": timestamp or datetime.now().isoformat(timespec="seconds"),
        "ticker": ticker.upper(), "side": side, "shares": float(shares),
        "exit_price": float(exit_price), "entry_timestamp": str(entry_timestamp),
        "reason": reason, "notes": notes,
    }
    init_logs(LIVE_LOG, path)
    pd.DataFrame([row])[EXIT_COLUMNS].to_csv(path, mode="a", header=False, index=False)
    return row


def _exit_keys(exits: pd.DataFrame) -> set:
    """(ticker, entry_timestamp) keys linking an exit back to its entry."""
    if exits.empty or "entry_timestamp" not in exits:
        return set()
    return {(r["ticker"], pd.Timestamp(r["entry_timestamp"]))
            for _, r in exits.iterrows()}


def load_logs(entry_path: Path = LIVE_LOG, exit_path: Path = EXIT_LOG
              ) -> tuple[pd.DataFrame, pd.DataFrame]:
    def read(path, cols):
        if not path.exists():
            return pd.DataFrame(columns=cols)
        df = pd.read_csv(path)
        # Both timestamp columns are parsed, so that an exit's back-reference
        # and the entry it points at compare equal regardless of how each was
        # written (ISO with a T, or a space-separated string).
        for col in ("timestamp", "entry_timestamp"):
            if col in df:
                df[col] = pd.to_datetime(df[col], errors="coerce", format="mixed")
        return df
    return read(entry_path, ENTRY_COLUMNS), read(exit_path, EXIT_COLUMNS)


def validate_logs(entries: pd.DataFrame, exits: pd.DataFrame) -> dict:
    """Schema and completeness checks, reported rather than raised."""
    issues = []
    for col in ENTRY_COLUMNS:
        if col not in entries.columns:
            issues.append(f"entries missing column: {col}")
    if not entries.empty:
        if entries["signal_value"].isna().any():
            issues.append("some entries have no signal_value -- attribution is "
                          "impossible for those trades")
        if entries["timestamp"].isna().any():
            issues.append("some entries have an unparseable timestamp")
        times = entries["timestamp"].dropna()
        if len(times) and (times.dt.hour == 0).all():
            issues.append("all entry timestamps are midnight -- execution times "
                          "look like dates, not fills")
    open_positions = 0
    unmatched_exits = 0
    if not entries.empty:
        matched = _exit_keys(exits)
        open_positions = sum(
            1 for _, r in entries.iterrows()
            if (r["ticker"], pd.Timestamp(r["timestamp"])) not in matched)
    if not exits.empty:
        entry_keys = {(r["ticker"], pd.Timestamp(r["timestamp"]))
                      for _, r in entries.iterrows()} if not entries.empty else set()
        unmatched_exits = sum(1 for k in _exit_keys(exits) if k not in entry_keys)
        if unmatched_exits:
            issues.append(f"{unmatched_exits} exit rows do not match any entry "
                          "by (ticker, entry_timestamp)")
    return {
        "n_entries": int(len(entries)),
        "n_exits": int(len(exits)),
        "n_open_positions": int(open_positions),
        "n_unmatched_exits": int(unmatched_exits),
        "first_entry": str(entries["timestamp"].min()) if len(entries) else None,
        "last_entry": str(entries["timestamp"].max()) if len(entries) else None,
        "issues": issues,
        "ok": not issues,
    }


# ---------------------------------------------------------------------------
# Live P&L reconstruction
# ---------------------------------------------------------------------------
def live_daily_pnl(entries: pd.DataFrame, exits: pd.DataFrame,
                   start: Optional[str] = None, end: Optional[str] = None
                   ) -> pd.DataFrame:
    """Daily mark-to-market P&L of the live book, from the logs alone.

    Positions are marked at the adjusted close of each day they are held.  The
    first and last marks use the *logged fill prices*, so the live curve
    reflects the actual manual intraday executions rather than an idealised
    close.
    """
    if entries.empty:
        return pd.DataFrame(columns=["pnl", "cum_pnl", "long_mv", "short_mv"])

    tickers = sorted(set(entries["ticker"]))
    start = start or str(pd.Timestamp(entries["timestamp"].min()).date())
    end = end or pd.Timestamp.today().normalize().strftime("%Y-%m-%d")
    data_mod.download_bars(tickers, start, end, verbose=False)
    bars = data_mod.load_bars(tickers)
    if not bars:
        raise RuntimeError("no price data for the live tickers")
    panel = data_mod.Panel.build(bars, start=start, end=end)
    adj = panel.adj_close

    exit_key = {}
    for _, r in exits.iterrows():
        exit_key[(r["ticker"], pd.Timestamp(r["entry_timestamp"]))] = r

    rows = {d: {"pnl": 0.0, "long_mv": 0.0, "short_mv": 0.0} for d in adj.index}
    for _, e in entries.iterrows():
        tk = e["ticker"]
        if tk not in adj.columns:
            continue
        sign = 1.0 if e["side"] == "long" else -1.0
        shares = sign * float(e["shares"])
        entry_day = pd.Timestamp(e["timestamp"]).normalize()
        x = exit_key.get((tk, pd.Timestamp(e["timestamp"])))
        exit_day = (pd.Timestamp(x["timestamp"]).normalize() if x is not None
                    else adj.index[-1])

        days = adj.index[(adj.index >= entry_day) & (adj.index <= exit_day)]
        if len(days) == 0:
            continue
        prev = float(e["entry_price"])
        for d in days:
            px = float(adj.loc[d, tk])
            if not np.isfinite(px):
                continue
            if d == exit_day and x is not None:
                px = float(x["exit_price"])
            rows[d]["pnl"] += shares * (px - prev)
            mv = shares * px
            if d != exit_day or x is None:
                rows[d]["long_mv" if mv > 0 else "short_mv"] += mv
            prev = px

    out = pd.DataFrame.from_dict(rows, orient="index").sort_index()
    out.index.name = "date"
    out = out.loc[out.index >= pd.Timestamp(start)]
    out["cum_pnl"] = out["pnl"].cumsum()
    return out


# ---------------------------------------------------------------------------
# The three-line comparison
# ---------------------------------------------------------------------------
def reconcile(live: pd.DataFrame, bt_costs_off, bt_costs_on,
              live_capital: float, outdir: Path,
              filename: str = "02_live_vs_backtest.png") -> tuple[Path, dict]:
    """Live, backtest costs-off, backtest costs-on -- one chart, one table.

    Normalised to cumulative P&L as a fraction of capital so the three curves
    are comparable despite different capital bases.
    """
    outdir.mkdir(parents=True, exist_ok=True)

    def curve(daily: pd.DataFrame, col: str, capital: float) -> pd.Series:
        return (daily[col].cumsum() / capital).rename(col)

    lo = bt_costs_off.daily
    ln = bt_costs_on.daily
    idx = live.index.union(lo.index).union(ln.index)
    live_c = (live["cum_pnl"] / live_capital).reindex(idx).ffill()
    off_c = curve(lo, "gross_pnl", bt_costs_off.cfg.initial_capital).reindex(idx).ffill()
    on_c = curve(ln, "net_pnl", bt_costs_on.cfg.initial_capital).reindex(idx).ffill()

    fig, ax = plt.subplots()
    ax.plot(idx, live_c * 100, lw=2.0, color="#27ae60", label="live (platform fills)")
    ax.plot(idx, off_c * 100, lw=1.6, color="#2980b9", ls="--",
            label="backtest, costs OFF")
    ax.plot(idx, on_c * 100, lw=1.6, color="#c0392b", label="backtest, costs ON")
    ax.axhline(0, color="k", lw=0.8)
    ax.set_ylabel("cumulative P&L (% of capital)")
    ax.set_title("Live vs backtest: costs-off validates execution, "
                 "costs-on measures the friction")
    ax.legend(fontsize=8)
    fig.tight_layout()
    path = outdir / filename
    fig.savefig(path, bbox_inches="tight")
    plt.close(fig)

    table = pd.DataFrame({"live": live_c, "backtest_costs_off": off_c,
                          "backtest_costs_on": on_c})
    table.to_csv(path.with_suffix(".csv"))

    joint = table.dropna()
    tracking = (joint["live"] - joint["backtest_costs_off"])
    daily_diff = joint["live"].diff() - joint["backtest_costs_off"].diff()
    report = {
        "final_live_pct": float(live_c.dropna().iloc[-1] * 100) if live_c.notna().any() else np.nan,
        "final_costs_off_pct": float(off_c.dropna().iloc[-1] * 100),
        "final_costs_on_pct": float(on_c.dropna().iloc[-1] * 100),
        "friction_estimate_pct": float(off_c.dropna().iloc[-1] * 100
                                       - on_c.dropna().iloc[-1] * 100),
        "live_vs_costs_off_final_gap_pct": float(tracking.iloc[-1] * 100) if len(tracking) else np.nan,
        "live_vs_costs_off_daily_corr": float(
            joint["live"].diff().corr(joint["backtest_costs_off"].diff()))
        if len(joint) > 5 else np.nan,
        "live_vs_costs_off_tracking_error_daily_bps": float(
            daily_diff.std(ddof=1) * 1e4) if len(daily_diff) > 5 else np.nan,
        "n_overlapping_days": int(len(joint)),
        "interpretation": (
            "The costs-off backtest should track live closely. A large gap or "
            "a low daily correlation means the execution assumptions differ "
            "from what actually happened, and the friction estimate below is "
            "not yet interpretable. The costs-off minus costs-on difference is "
            "the modelled friction: spread plus borrow plus impact plus "
            "commission, which is the limits-to-arbitrage measurement."),
    }
    print(f"[live] {path.name}: friction estimate "
          f"{report['friction_estimate_pct']:.2f}% of capital over "
          f"{report['n_overlapping_days']} days")
    return path, report


def statistical_honesty_note(n_weeks: int = 15) -> str:
    """The caveat the README requires be stated, not left to be inferred."""
    se = np.sqrt(52.0 / max(n_weeks, 1))
    return (
        f"The live track covers {n_weeks} weeks. The standard error on an "
        f"annualised Sharpe estimated from {n_weeks} weeks of data is roughly "
        f"+/-{se:.1f}. A live Sharpe of 1.0 and a live Sharpe of -0.5 are not "
        f"distinguishable at this sample size. The live result is an "
        f"out-of-sample *observation*, not evidence for or against the "
        f"hypothesis. For a dollar-neutral book the honest hurdle is zero, not "
        f"SPY; both are reported, and the pre-registration names which is "
        f"primary.")
