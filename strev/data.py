"""Daily OHLCV download, caching, and price adjustment.

Two rules from the README are enforced structurally here rather than left to
the caller's discipline:

* **Adjusted vs. raw.**  Returns are always computed from adjusted prices;
  share counts, commissions, and position limits always use raw prices.  The
  :class:`Panel` exposes both under names that make the mistake visible.
* **Corporate actions.**  A 1:10 reverse split reads as a +900% return and
  would dominate the top decile.  :func:`corporate_action_flags` finds the
  suspects; :func:`Panel.build` drops them from the signal input and reports
  the count.

Survivorship: yfinance returns surviving tickers only.  Nothing in this module
can fix that.  It is bounded, not solved, by the current-S&P-500 run described
in the README, and it must be stated in findings.md.
"""
from __future__ import annotations

import json
import time
import warnings
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Sequence

import numpy as np
import pandas as pd

warnings.filterwarnings("ignore", category=FutureWarning)

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
BARS_DIR = DATA_DIR / "bars"
MISSING_FILE = DATA_DIR / "missing_tickers.txt"

FIELDS = ["open", "high", "low", "close", "adj_close", "volume"]


# ---------------------------------------------------------------------------
# Download and cache
# ---------------------------------------------------------------------------
def _read_missing() -> set[str]:
    if MISSING_FILE.exists():
        return {ln.strip() for ln in MISSING_FILE.read_text().splitlines() if ln.strip()}
    return set()


def _append_missing(tickers: Iterable[str]) -> None:
    tickers = sorted(set(tickers) - _read_missing())
    if not tickers:
        return
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    with MISSING_FILE.open("a") as fh:
        for t in tickers:
            fh.write(t + "\n")


COVERAGE_FILE = DATA_DIR / "bars" / "_coverage.json"


def _read_coverage() -> dict:
    """Requested date range behind each cached file.

    The cache stores what a *request* asked for, not what came back.  Without
    that, a file fetched for 2021-2023 is indistinguishable from a company that
    only listed in 2021, and a later run asking for 2015 onward silently reuses
    the short file.  That is not a hypothetical: an early smoke test run with
    ``--max-tickers`` truncated 929 names to a two-year window, and the full
    study then built its universe from them without complaint.
    """
    if COVERAGE_FILE.exists():
        try:
            return json.loads(COVERAGE_FILE.read_text())
        except Exception:
            return {}
    return {}


def _write_coverage(cov: dict) -> None:
    COVERAGE_FILE.parent.mkdir(parents=True, exist_ok=True)
    COVERAGE_FILE.write_text(json.dumps(cov, indent=0, sort_keys=True))


def _needs_download(ticker: str, start: str, end: str, cov: dict) -> bool:
    if not _bar_path(ticker).exists():
        return True
    entry = cov.get(ticker)
    if not entry:
        return True                       # unknown provenance: refetch once
    return entry.get("start", "9999") > start or entry.get("end", "0000") < end


def _bar_path(ticker: str) -> Path:
    # Ticker symbols contain characters that are awkward in filenames (BRK.B,
    # BF-B).  Normalise for the cache, keep the original in the frame columns.
    safe = ticker.replace("/", "_").replace("\\", "_").replace(".", "-")
    return BARS_DIR / f"{safe}.parquet"


def _normalise_yf(raw: pd.DataFrame, tickers: Sequence[str]) -> dict[str, pd.DataFrame]:
    """Split a yfinance multi-ticker frame into one frame per ticker."""
    out: dict[str, pd.DataFrame] = {}
    rename = {
        "Open": "open", "High": "high", "Low": "low", "Close": "close",
        "Adj Close": "adj_close", "Volume": "volume",
    }
    if isinstance(raw.columns, pd.MultiIndex):
        level0 = set(raw.columns.get_level_values(0))
        by_field = bool(level0 & set(rename))
        for t in tickers:
            try:
                sub = raw.xs(t, axis=1, level=1) if by_field else raw.xs(t, axis=1, level=0)
            except KeyError:
                continue
            out[t] = sub.rename(columns=rename)
    else:
        if len(tickers) == 1:
            out[tickers[0]] = raw.rename(columns=rename)
    cleaned = {}
    for t, df in out.items():
        df = df.rename(columns=rename)
        keep = [c for c in FIELDS if c in df.columns]
        if not keep:
            continue
        df = df[keep].dropna(how="all")
        if df.empty:
            continue
        df.index = pd.to_datetime(df.index).tz_localize(None).normalize()
        df = df[~df.index.duplicated(keep="last")].sort_index()
        cleaned[t] = df.astype("float64")
    return cleaned


def download_bars(
    tickers: Sequence[str],
    start: str,
    end: str | None = None,
    *,
    chunk: int = 100,
    force: bool = False,
    skip_known_missing: bool = True,
    verbose: bool = True,
) -> list[str]:
    """Download daily bars for ``tickers``, caching one parquet file per name.

    Returns the list of tickers that now have cached data.  Re-running only
    fetches names that are absent from the cache, so the download is resumable
    and a normal run costs nothing.
    """
    import yfinance as yf

    BARS_DIR.mkdir(parents=True, exist_ok=True)
    end = end or pd.Timestamp.today().normalize().strftime("%Y-%m-%d")
    known_missing = _read_missing() if skip_known_missing else set()

    cov = _read_coverage()
    todo = [t for t in dict.fromkeys(tickers)
            if force or (_needs_download(t, start, end, cov)
                         and t not in known_missing)]
    if verbose and todo:
        print(f"[data] downloading {len(todo)} tickers "
              f"({len(tickers) - len(todo)} already cover {start}..{end})")

    failed: list[str] = []
    for i in range(0, len(todo), chunk):
        batch = todo[i:i + chunk]
        got: dict[str, pd.DataFrame] = {}
        for attempt in range(3):
            try:
                raw = yf.download(batch, start=start, end=end, auto_adjust=False,
                                  progress=False, threads=True, group_by="column")
                got = _normalise_yf(raw, batch)
                break
            except Exception as exc:                      # network flakiness
                if attempt == 2:
                    print(f"[data] batch failed permanently: {exc}")
                    got = {}
                else:
                    time.sleep(2 * (attempt + 1))
        for t, df in got.items():
            df.to_parquet(_bar_path(t))
            cov[t] = {"start": start, "end": end}
        _write_coverage(cov)
        failed.extend([t for t in batch if t not in got])
        if verbose:
            done = min(i + chunk, len(todo))
            print(f"[data]   {done}/{len(todo)} ({len(failed)} missing so far)")

    _append_missing(failed)
    _write_coverage(cov)
    return [t for t in dict.fromkeys(tickers) if _bar_path(t).exists()]


def load_bars(tickers: Sequence[str],
              columns: Sequence[str] | None = None) -> dict[str, pd.DataFrame]:
    """Read cached bars.  Silently skips names with no cache file.

    ``columns`` restricts the read to a subset of fields, which matters when
    screening thousands of names: the eligibility prefilter needs only close
    and volume, and reading the other four fields would triple its footprint.
    """
    out = {}
    cols = list(columns) if columns else None
    for t in dict.fromkeys(tickers):
        p = _bar_path(t)
        if p.exists():
            out[t] = pd.read_parquet(p, columns=cols)
    return out


# ---------------------------------------------------------------------------
# Panel
# ---------------------------------------------------------------------------
@dataclass
class Panel:
    """Aligned price/volume panel: rows are dates, columns are tickers.

    ``adj_*`` frames are for *returns*.  ``raw_*`` frames are for *share
    counts, commissions and position limits*.  Never cross them.
    """

    adj_close: pd.DataFrame
    adj_open: pd.DataFrame
    adj_high: pd.DataFrame
    adj_low: pd.DataFrame
    raw_close: pd.DataFrame
    raw_open: pd.DataFrame
    volume: pd.DataFrame

    # Derived, filled by build()
    rets: pd.DataFrame = field(default_factory=pd.DataFrame)
    adv_dollar: pd.DataFrame = field(default_factory=pd.DataFrame)
    adv_shares: pd.DataFrame = field(default_factory=pd.DataFrame)
    vol_daily: pd.DataFrame = field(default_factory=pd.DataFrame)
    amihud: pd.DataFrame = field(default_factory=pd.DataFrame)
    suspect: pd.DataFrame = field(default_factory=pd.DataFrame)
    last_valid: pd.Series = field(default_factory=pd.Series)
    notes: dict = field(default_factory=dict)

    # -- construction -------------------------------------------------------
    @classmethod
    def build(
        cls,
        bars: dict[str, pd.DataFrame],
        *,
        start: str | None = None,
        end: str | None = None,
        vol_window: int = 20,
        adv_window: int = 20,
        max_abs_daily_move: float = 0.50,
    ) -> "Panel":
        if not bars:
            raise ValueError("no bars supplied")

        def wide(fieldname: str) -> pd.DataFrame:
            cols = {t: df[fieldname] for t, df in bars.items() if fieldname in df}
            return pd.DataFrame(cols).sort_index()

        close = wide("close")
        adj_close = wide("adj_close")
        open_ = wide("open")
        high = wide("high")
        low = wide("low")
        volume = wide("volume")

        idx = adj_close.index
        if start is not None:
            idx = idx[idx >= pd.Timestamp(start)]
        if end is not None:
            idx = idx[idx <= pd.Timestamp(end)]
        cols = adj_close.columns

        def align(df):
            return df.reindex(index=idx, columns=cols).astype("float64")

        close, adj_close = align(close), align(adj_close)
        open_, high, low, volume = align(open_), align(high), align(low), align(volume)

        # Non-positive prices are data errors, not information.
        for df in (close, adj_close, open_, high, low):
            df[df <= 0] = np.nan

        # One adjustment factor per name-day carries splits and dividends from
        # the close onto the other price points.
        factor = adj_close / close
        adj_open = open_ * factor
        adj_high = high * factor
        adj_low = low * factor
        del factor, high, low

        rets = adj_close.pct_change(fill_method=None)

        suspect = corporate_action_flags(rets, max_abs_daily_move)

        dv = close * volume
        adv_dollar = dv.rolling(adv_window, min_periods=max(5, adv_window // 2)).median()
        adv_shares = volume.rolling(adv_window, min_periods=max(5, adv_window // 2)).median()
        vol_daily = rets.rolling(vol_window, min_periods=max(5, vol_window // 2)).std()

        # Amihud (2002) illiquidity: mean |return| per dollar of volume,
        # scaled by 1e6 so the numbers are readable.
        illiq = (rets.abs() / dv.replace(0.0, np.nan)) * 1e6
        amihud = illiq.rolling(adv_window, min_periods=max(5, adv_window // 2)).mean()
        del dv, illiq

        last_valid = adj_close.apply(lambda s: s.last_valid_index())

        notes = {
            "n_tickers": int(len(cols)),
            "n_days": int(len(idx)),
            "first_date": str(idx[0].date()) if len(idx) else None,
            "last_date": str(idx[-1].date()) if len(idx) else None,
            "suspect_moves": int(suspect.to_numpy().sum()),
            "suspect_threshold": max_abs_daily_move,
        }

        return cls(
            adj_close=adj_close, adj_open=adj_open, adj_high=adj_high,
            adj_low=adj_low, raw_close=close, raw_open=open_, volume=volume,
            rets=rets, adv_dollar=adv_dollar,
            adv_shares=adv_shares, vol_daily=vol_daily, amihud=amihud,
            suspect=suspect, last_valid=last_valid, notes=notes,
        )

    # -- derived on demand ---------------------------------------------------
    @property
    def adj_hl2(self) -> pd.DataFrame:
        """Bounce-resistant price: the adjusted midpoint of the daily range."""
        return (self.adj_high + self.adj_low) / 2.0

    @property
    def dollar_volume(self) -> pd.DataFrame:
        return self.raw_close * self.volume

    # -- convenience --------------------------------------------------------
    @property
    def dates(self) -> pd.DatetimeIndex:
        return self.adj_close.index

    @property
    def tickers(self) -> pd.Index:
        return self.adj_close.columns

    def slice_dates(self, start=None, end=None) -> "Panel":
        idx = self.dates
        if start is not None:
            idx = idx[idx >= pd.Timestamp(start)]
        if end is not None:
            idx = idx[idx <= pd.Timestamp(end)]
        out = Panel(
            adj_close=self.adj_close.loc[idx], adj_open=self.adj_open.loc[idx],
            adj_high=self.adj_high.loc[idx], adj_low=self.adj_low.loc[idx],
            raw_close=self.raw_close.loc[idx],
            raw_open=self.raw_open.loc[idx], volume=self.volume.loc[idx],
            rets=self.rets.loc[idx],
            adv_dollar=self.adv_dollar.loc[idx], adv_shares=self.adv_shares.loc[idx],
            vol_daily=self.vol_daily.loc[idx], amihud=self.amihud.loc[idx],
            suspect=self.suspect.loc[idx], last_valid=self.last_valid,
            notes=dict(self.notes),
        )
        return out

    def price(self, kind: str) -> pd.DataFrame:
        """Adjusted price frame for a boundary kind ('close' or 'open')."""
        return self.adj_close if kind == "close" else self.adj_open

    def raw_price(self, kind: str) -> pd.DataFrame:
        return self.raw_close if kind == "close" else self.raw_open


def corporate_action_flags(rets: pd.DataFrame, threshold: float = 0.50) -> pd.DataFrame:
    """Boolean frame flagging |daily adjusted move| above ``threshold``.

    A genuine 60% single-day move happens (biotech readouts, takeovers).  A
    900% one is a reverse split that the adjustment failed to catch.  Flagged
    name-days are excluded from *signal formation* and reported, rather than
    silently included where they would dominate the extreme deciles.
    """
    return rets.abs() > threshold


# ---------------------------------------------------------------------------
# Benchmark
# ---------------------------------------------------------------------------
def load_benchmark(symbol: str, start: str, end: str | None = None) -> pd.Series:
    """Daily total returns for the benchmark (SPY by default)."""
    download_bars([symbol], start, end, verbose=False)
    bars = load_bars([symbol])
    if symbol not in bars:
        raise RuntimeError(f"benchmark {symbol} unavailable")
    adj = bars[symbol]["adj_close"]
    adj.index = pd.to_datetime(adj.index).tz_localize(None).normalize()
    return adj.pct_change(fill_method=None).rename(symbol)
