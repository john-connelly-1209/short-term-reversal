"""Walk-forward validation with purging and embargo.

Never split randomly.  Stock-day returns are cross-sectionally correlated, so
a random split puts day ``t`` in train and day ``t+1`` in test and the model is
then evaluated on nearly the information it was fitted on.  Splits here are
strictly chronological: fit on 2015-2018, test 2019, roll forward one year,
repeat.

Purge and embargo.  With a ``k``-day signal and a ``k``-day hold, an
observation straddling a split boundary overlaps both sides.  A ``2k``-day
window is purged from the end of each training block and embargoed from the
start of each test block.

A note on what "fit" means here.  The reversal strategy has no fitted
parameters -- that is deliberate, and it is why the training blocks exist
mainly to keep the reporting honest about which windows were looked at while
developing.  The one genuinely fitted object in the project is the MFE
take-profit quantile, and :func:`run_walk_forward` therefore accepts a
``fit_fn`` so that anything estimated is estimated on the training block only.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Optional

import numpy as np
import pandas as pd

from . import metrics
from .config import (WALKFORWARD_FIRST_TEST_YEAR, WALKFORWARD_TRAIN_START,
                     BacktestConfig)


@dataclass(frozen=True)
class Window:
    train_start: pd.Timestamp
    train_end: pd.Timestamp
    test_start: pd.Timestamp
    test_end: pd.Timestamp
    purge_days: int

    @property
    def label(self) -> str:
        return f"test_{self.test_start.year}"

    def as_dict(self) -> dict:
        return {
            "window": self.label,
            "train_start": str(self.train_start.date()),
            "train_end": str(self.train_end.date()),
            "test_start": str(self.test_start.date()),
            "test_end": str(self.test_end.date()),
            "purge_embargo_days": self.purge_days,
        }


def walk_forward_windows(dates: pd.DatetimeIndex, k: int,
                         first_test_year: int = WALKFORWARD_FIRST_TEST_YEAR,
                         train_start_year: int = WALKFORWARD_TRAIN_START,
                         expanding: bool = True) -> list[Window]:
    """Chronological windows with a ``2k``-day purge/embargo at each boundary."""
    dates = pd.DatetimeIndex(dates)
    if len(dates) == 0:
        return []
    purge = 2 * k
    last_year = int(dates[-1].year)
    out: list[Window] = []

    for year in range(first_test_year, last_year + 1):
        test_mask = dates.year == year
        if test_mask.sum() < 20:
            continue
        test_days = dates[test_mask]
        # Embargo: drop the first 2k test days, whose signals were formed from
        # prices inside the training block.
        if len(test_days) <= purge:
            continue
        test_start = test_days[purge]
        test_end = test_days[-1]

        train_days = dates[dates < test_days[0]]
        if expanding:
            train_days = train_days[train_days.year >= train_start_year]
        else:
            train_days = train_days[train_days.year >= year - 4]
        if len(train_days) <= purge + 20:
            continue
        # Purge: drop the last 2k training days, whose holding periods run into
        # the test block.
        train_end = train_days[-(purge + 1)]
        out.append(Window(train_start=train_days[0], train_end=train_end,
                          test_start=test_start, test_end=test_end,
                          purge_days=purge))
    return out


def slice_window(result, window: Window, part: str = "test"):
    start, end = ((window.test_start, window.test_end) if part == "test"
                  else (window.train_start, window.train_end))
    return result.slice_dates(start, end)


def run_walk_forward(result, cfg: BacktestConfig,
                     benchmark: Optional[pd.Series] = None,
                     fit_fn: Optional[Callable[[object, Window], dict]] = None,
                     **window_kwargs) -> pd.DataFrame:
    """Per-window statistics for an already-run backtest.

    Because the strategy fits nothing, one continuous engine pass sliced into
    windows is identical to re-running it per window -- and cheaper.  Anything
    that *is* fitted goes through ``fit_fn``, which only ever sees the training
    slice, and whose output is merged into that window's row.
    """
    windows = walk_forward_windows(result.daily.index, cfg.k, **window_kwargs)
    rows = []
    for w in windows:
        test = slice_window(result, w, "test")
        if len(test.daily) < 20:
            continue
        row = w.as_dict()
        row.update({
            "sharpe_gross": metrics.sharpe(test.ret_gross),
            "sharpe_net": metrics.sharpe(test.ret_net),
            "ann_return_gross": metrics.annualised_return(test.ret_gross),
            "ann_return_net": metrics.annualised_return(test.ret_net),
            "max_drawdown_net": metrics.max_drawdown(test.daily["equity_net"])[0],
            "hit_rate_daily_net": metrics.hit_rate(test.ret_net),
            "n_days": int(len(test.daily)),
        })
        if benchmark is not None:
            row["beta_to_benchmark"], row["r2_to_benchmark"] = metrics.beta_to(
                test.ret_net, benchmark)
        if fit_fn is not None:
            train = slice_window(result, w, "train")
            row.update(fit_fn(train, w))
        rows.append(row)

    df = pd.DataFrame(rows)
    if not df.empty:
        # Stability across out-of-sample windows is the point of the exercise,
        # so report the dispersion as prominently as the average.
        df.attrs["mean_test_sharpe_net"] = float(df["sharpe_net"].mean())
        df.attrs["std_test_sharpe_net"] = float(df["sharpe_net"].std(ddof=1))
        df.attrs["n_windows"] = int(len(df))
        df.attrs["n_windows_positive_net"] = int((df["sharpe_net"] > 0).sum())
    return df


def stability_note(wf: pd.DataFrame) -> str:
    if wf.empty:
        return "No walk-forward windows available."
    pos = int((wf["sharpe_net"] > 0).sum())
    return (f"{len(wf)} out-of-sample windows; net Sharpe positive in {pos}. "
            f"Mean {wf['sharpe_net'].mean():.2f}, "
            f"std {wf['sharpe_net'].std(ddof=1):.2f}. "
            f"With ~{int(wf['n_days'].mean())} days per window the standard "
            f"error on a single window's Sharpe is roughly "
            f"{np.sqrt(252 / max(wf['n_days'].mean(), 1)):.2f}; treat any one "
            f"window as an observation, not evidence.")
