"""The reversal signal.

    signal[i, t] = -1 * (cumulative return of i over days t-k .. t-1)

Written as ``-price.pct_change(k).shift(1)``, which makes the no-lookahead
property structural: the value on row ``t`` is a function of prices on rows
``t-1`` and ``t-1-k`` only.  :func:`assert_no_lookahead` re-checks it
numerically anyway, because "structural" arguments are how backtests cheat.

Two price choices are supported.  ``close`` is the naive one and carries the
full bid-ask bounce.  ``hl2`` uses ``(high + low) / 2``, which is far less
sensitive to which side of the spread the closing print landed on.  The
difference between them, together with the skip-day comparison in the engine,
is the project's measurement of the bounce contribution.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .config import BacktestConfig
from .data import Panel


def signal_price_frame(panel: Panel, kind: str) -> pd.DataFrame:
    if kind == "close":
        return panel.adj_close
    if kind == "hl2":
        return panel.adj_hl2
    raise ValueError(f"unknown signal price {kind!r}")


def raw_signal(panel: Panel, k: int, price: str = "close",
               exclude_suspect: bool = True) -> pd.DataFrame:
    """Negated trailing k-day return, usable on row ``t``.

    Name-days whose lookback window contains a suspected corporate action
    (|daily move| > threshold) are set to NaN rather than allowed into the
    extreme deciles, where a mis-adjusted reverse split would otherwise sit
    every single day.
    """
    px = signal_price_frame(panel, price)
    sig = -px.pct_change(k, fill_method=None).shift(1)

    if exclude_suspect and not panel.suspect.empty:
        contaminated = panel.suspect.rolling(k, min_periods=1).max().shift(1)
        sig = sig.mask(contaminated.fillna(0.0).astype(bool))
    return sig


def normalize(sig: pd.DataFrame, eligible: pd.DataFrame,
              method: str = "rank") -> pd.DataFrame:
    """Cross-sectional normalisation, computed within the eligible set only.

    ``rank``   -> uniform on [-0.5, +0.5] each day (robust, the default)
    ``zscore`` -> demeaned and scaled by the cross-sectional standard deviation
    """
    masked = sig.where(eligible.reindex_like(sig).fillna(False))
    if method == "rank":
        r = masked.rank(axis=1, method="average")
        n = masked.notna().sum(axis=1)
        out = r.sub(0.5, axis=0).div(n.replace(0, np.nan), axis=0) - 0.5
        return out.where(n.gt(1), np.nan)
    if method == "zscore":
        mu = masked.mean(axis=1)
        sd = masked.std(axis=1).replace(0, np.nan)
        return masked.sub(mu, axis=0).div(sd, axis=0)
    raise ValueError(f"unknown normalization {method!r}")


def build_signal(panel: Panel, eligible: pd.DataFrame, cfg: BacktestConfig
                 ) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Return ``(raw, normalised)`` signal frames for a configuration.

    Applies the two verification transforms when the config asks for them, so
    that a shuffle or sign-flip run exercises exactly the same code path as a
    live run -- the whole point of those tests.
    """
    raw = raw_signal(panel, cfg.k, cfg.signal_price)

    if cfg.flip_signal:
        raw = -raw

    if cfg.shuffle_signal:
        raw = shuffle_within_days(raw, eligible, seed=cfg.shuffle_seed)

    norm = normalize(raw, eligible, cfg.normalization)
    return raw, norm


def shuffle_within_days(sig: pd.DataFrame, eligible: pd.DataFrame,
                        seed: int = 0) -> pd.DataFrame:
    """Permute the signal across stocks within each day.

    Preserves the cross-sectional distribution and the number of tradeable
    names per day, destroying only the stock-signal correspondence.  Net Sharpe
    must collapse to zero; if it does not, the P&L accounting has a bug.
    """
    rng = np.random.default_rng(seed)
    elig = eligible.reindex_like(sig).fillna(False).to_numpy()
    vals = sig.to_numpy(dtype="float64", copy=True)
    for r in range(vals.shape[0]):
        row_ok = elig[r] & np.isfinite(vals[r])
        idx = np.flatnonzero(row_ok)
        if idx.size > 1:
            vals[r, idx] = vals[r, rng.permutation(idx)]
    return pd.DataFrame(vals, index=sig.index, columns=sig.columns)


def assert_no_lookahead(panel: Panel, sig: pd.DataFrame, k: int,
                        price: str = "close", n_checks: int = 200,
                        seed: int = 0) -> int:
    """Recompute sampled signal values from first principles and compare.

    Verifies that the value on row ``t`` equals ``-(P[t-1]/P[t-1-k] - 1)``,
    i.e. that nothing from day ``t`` or later leaked in.  Raises on mismatch.
    """
    px = signal_price_frame(panel, price)
    rng = np.random.default_rng(seed)
    rows = np.flatnonzero(sig.notna().any(axis=1).to_numpy())
    rows = rows[rows > k + 1]
    if rows.size == 0:
        return 0
    checked = 0
    for _ in range(n_checks):
        t = int(rng.choice(rows))
        col_idx = np.flatnonzero(sig.iloc[t].notna().to_numpy())
        if col_idx.size == 0:
            continue
        j = int(rng.choice(col_idx))
        tk = sig.columns[j]
        expected = -(px.iloc[t - 1, j] / px.iloc[t - 1 - k, j] - 1.0)
        got = sig.iloc[t, j]
        if not np.isfinite(expected):
            continue
        if not np.isclose(expected, got, rtol=1e-9, atol=1e-12):
            raise AssertionError(
                f"lookahead check failed for {tk} on {sig.index[t].date()}: "
                f"expected {expected:.10f}, got {got:.10f}")
        checked += 1
    return checked


# ---------------------------------------------------------------------------
# Helpers used by the diagnostics
# ---------------------------------------------------------------------------
def forward_return(panel: Panel, k: int, entry_kind: str = "close",
                   skip_day: bool = True) -> pd.DataFrame:
    """Return realised over the holding window that a signal on row ``t`` buys.

    ``skip_day``  entry at the open of ``t+1``, exit at the open of ``t+1+k``
    otherwise     entry at the close of ``t``, exit at the close of ``t+k``

    Aligned back to row ``t`` so it can be paired directly with the signal.
    """
    if skip_day:
        px = panel.adj_open
        entry = px.shift(-1)
        exit_ = px.shift(-(1 + k))
    else:
        px = panel.adj_close
        entry = px
        exit_ = px.shift(-k)
    return exit_ / entry - 1.0


def decile_labels(sig: pd.DataFrame, eligible: pd.DataFrame,
                  n_buckets: int = 10) -> pd.DataFrame:
    """Bucket 0 = lowest signal (biggest recent winners, the short leg)."""
    masked = sig.where(eligible.reindex_like(sig).fillna(False))
    r = masked.rank(axis=1, method="first")
    n = masked.notna().sum(axis=1)
    q = (r.sub(1).div(n.replace(0, np.nan), axis=0) * n_buckets)
    return np.floor(q).clip(upper=n_buckets - 1).where(masked.notna())
