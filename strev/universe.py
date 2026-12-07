"""Universe construction.

Universe A (liquid) uses point-in-time S&P 500 membership, reconstructed by
walking the Wikipedia "selected changes" table backwards from today's
constituent list.  Universe B (illiquid) ranks the investable US common-stock
list by market cap at each rebalance and takes ranks 1000-3000.

Two honesty flags travel with the result in ``UniverseBuild.notes`` and are
meant to be copied into findings.md:

``membership_is_pit``
    False when a current constituent snapshot was applied to the whole history.
``cap_source``
    ``"shares_full"`` (historical share counts, point-in-time),
    ``"shares_current"`` (today's share count applied backwards -- biased), or
    ``"dollar_volume_proxy"`` (no market cap at all -- a documented deviation
    from the README's ranking rule).
"""
from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from io import StringIO
from pathlib import Path
from typing import Sequence

import numpy as np
import pandas as pd
import requests

from .config import BacktestConfig, UniverseSpec
from .data import DATA_DIR, Panel

UA = {"User-Agent": "Mozilla/5.0 (short-term-reversal research project)"}
WIKI_SP500 = "https://en.wikipedia.org/wiki/List_of_S%26P_500_companies"
NASDAQ_FILES = [
    "https://www.nasdaqtrader.com/dynamic/SymDir/nasdaqlisted.txt",
    "https://www.nasdaqtrader.com/dynamic/SymDir/otherlisted.txt",
]

SHARES_DIR = DATA_DIR / "shares"
UNIVERSE_CACHE = DATA_DIR / "universe"


# ---------------------------------------------------------------------------
# Ticker symbol normalisation
# ---------------------------------------------------------------------------
def yf_symbol(sym: str) -> str:
    """NASDAQ/Wikipedia symbology -> yfinance symbology (BRK.B -> BRK-B)."""
    return sym.strip().upper().replace(".", "-").replace("$", "-P")


# ---------------------------------------------------------------------------
# S&P 500, point in time
# ---------------------------------------------------------------------------
def _wiki_tables() -> list[pd.DataFrame]:
    cache = UNIVERSE_CACHE / "sp500_wiki.html"
    UNIVERSE_CACHE.mkdir(parents=True, exist_ok=True)
    if cache.exists():
        html = cache.read_text(encoding="utf-8", errors="ignore")
    else:
        html = requests.get(WIKI_SP500, headers=UA, timeout=30).text
        cache.write_text(html, encoding="utf-8")
    return pd.read_html(StringIO(html))


def sp500_current() -> list[str]:
    """Today's S&P 500 constituents.  Survivorship-biased by construction."""
    for tbl in _wiki_tables():
        cols = [str(c) for c in tbl.columns]
        if any(c.lower().startswith("symbol") for c in cols):
            col = next(c for c in tbl.columns if str(c).lower().startswith("symbol"))
            return sorted({yf_symbol(s) for s in tbl[col].astype(str)})
    raise RuntimeError("could not locate the S&P 500 constituents table")


def sp500_changes() -> pd.DataFrame:
    """Historical add/remove events, newest first.

    Columns: date, added, removed.  Rows with neither are dropped.
    """
    for tbl in _wiki_tables():
        flat = [" ".join(str(x) for x in c) if isinstance(c, tuple) else str(c)
                for c in tbl.columns]
        joined = " ".join(flat).lower()
        if "added" in joined and "removed" in joined and "date" in joined:
            tbl = tbl.copy()
            tbl.columns = flat
            date_col = next(c for c in flat if "date" in c.lower())
            add_col = next((c for c in flat
                            if "added" in c.lower() and "ticker" in c.lower()), None)
            rem_col = next((c for c in flat
                            if "removed" in c.lower() and "ticker" in c.lower()), None)
            if add_col is None or rem_col is None:
                continue
            out = pd.DataFrame({
                "date": pd.to_datetime(tbl[date_col], errors="coerce"),
                "added": tbl[add_col].astype(str).str.strip(),
                "removed": tbl[rem_col].astype(str).str.strip(),
            })
            bad = {"nan", "", "—", "-", "none"}
            out["added"] = out["added"].where(~out["added"].str.lower().isin(bad))
            out["removed"] = out["removed"].where(~out["removed"].str.lower().isin(bad))
            out = out.dropna(subset=["date"])
            out = out[out["added"].notna() | out["removed"].notna()]
            out["added"] = out["added"].map(lambda s: yf_symbol(s) if isinstance(s, str) else s)
            out["removed"] = out["removed"].map(lambda s: yf_symbol(s) if isinstance(s, str) else s)
            return out.sort_values("date", ascending=False).reset_index(drop=True)
    raise RuntimeError("could not locate the S&P 500 changes table")


SP500_PIT_URL = (
    "https://raw.githubusercontent.com/fja05680/sp500/master/"
    "S%26P%20500%20Historical%20Components%20%26%20Changes%20(Updated).csv"
)


def sp500_pit_snapshots(refresh: bool = False) -> pd.DataFrame | None:
    """Point-in-time constituent snapshots: ``date`` -> full member list.

    Sourced from the public fja05680/sp500 dataset, which reconstructs the
    index membership back to 1996 and, crucially, **includes names that were
    later removed or went bankrupt**.  That does not repair the survivorship
    problem in the *price* data -- yfinance still has no bars for many of
    them -- but it does mean membership itself is not back-filled from today.
    """
    UNIVERSE_CACHE.mkdir(parents=True, exist_ok=True)
    cache = UNIVERSE_CACHE / "sp500_pit.csv"
    if cache.exists() and not refresh:
        raw = cache.read_text(encoding="utf-8")
    else:
        try:
            resp = requests.get(SP500_PIT_URL, headers=UA, timeout=60)
            resp.raise_for_status()
            raw = resp.text
            cache.write_text(raw, encoding="utf-8")
        except Exception as exc:                              # pragma: no cover
            print(f"[universe] point-in-time S&P snapshots unavailable: {exc}")
            return None
    df = pd.read_csv(StringIO(raw))
    if not {"date", "tickers"} <= set(df.columns):
        return None
    df["date"] = pd.to_datetime(df["date"], errors="coerce")
    return df.dropna(subset=["date"]).sort_values("date").reset_index(drop=True)


def sp500_membership(dates: pd.DatetimeIndex) -> tuple[pd.DataFrame, bool, list[str]]:
    """Boolean membership frame over ``dates``.

    Returns ``(membership, is_point_in_time, all_tickers_ever)``.

    Preferred path: the point-in-time snapshot file, forward-filled onto the
    trading calendar.  Fallback: walk the Wikipedia change log backwards from
    today's constituents.  Last resort: today's list applied to all history,
    which is flagged by ``is_point_in_time=False`` and must be disclosed.
    """
    dates = pd.DatetimeIndex(dates)

    snaps = sp500_pit_snapshots()
    if snaps is not None and len(snaps):
        members_by_date = {
            d: {yf_symbol(t) for t in str(ts).split(",") if t.strip()}
            for d, ts in zip(snaps["date"], snaps["tickers"])
        }
        snap_dates = pd.DatetimeIndex(sorted(members_by_date))
        ever = sorted(set().union(*members_by_date.values()))
        col_of = {t: i for i, t in enumerate(ever)}
        mat = np.zeros((len(dates), len(ever)), dtype=bool)
        # Each trading day inherits the most recent snapshot at or before it.
        pos = snap_dates.searchsorted(dates, side="right") - 1
        for r, p in enumerate(pos):
            if p < 0:
                continue
            for t in members_by_date[snap_dates[p]]:
                mat[r, col_of[t]] = True
        return pd.DataFrame(mat, index=dates, columns=ever), True, ever

    current = set(sp500_current())
    try:
        changes = sp500_changes()
        pit = True
    except Exception as exc:                                  # pragma: no cover
        print(f"[universe] S&P change log unavailable ({exc}); "
              "falling back to a current snapshot applied to all history")
        changes = pd.DataFrame(columns=["date", "added", "removed"])
        pit = False

    members = set(current)
    ever = set(current)
    # Build membership from newest date backwards.
    rows: dict[pd.Timestamp, set[str]] = {}
    ci = 0
    changes = changes.sort_values("date", ascending=False).reset_index(drop=True)
    for d in dates[::-1]:
        while ci < len(changes) and changes.loc[ci, "date"] > d:
            add, rem = changes.loc[ci, "added"], changes.loc[ci, "removed"]
            if isinstance(add, str):
                members.discard(add)
            if isinstance(rem, str):
                members.add(rem)
                ever.add(rem)
            ci += 1
        rows[d] = set(members)

    ever_sorted = sorted(ever)
    mat = np.zeros((len(dates), len(ever_sorted)), dtype=bool)
    col_of = {t: i for i, t in enumerate(ever_sorted)}
    for r, d in enumerate(dates):
        for t in rows[d]:
            j = col_of.get(t)
            if j is not None:
                mat[r, j] = True
    return pd.DataFrame(mat, index=dates, columns=ever_sorted), pit, ever_sorted


# ---------------------------------------------------------------------------
# Investable US common-stock list
# ---------------------------------------------------------------------------
def us_common_stocks(refresh: bool = False) -> list[str]:
    """Listed US common stocks from the NASDAQ Trader symbol directories.

    ETFs, test issues, warrants, units, rights and preferreds are removed --
    a reversal study on a closed-end fund's discount is a different paper.
    """
    UNIVERSE_CACHE.mkdir(parents=True, exist_ok=True)
    cache = UNIVERSE_CACHE / "us_common.txt"
    if cache.exists() and not refresh:
        return [ln.strip() for ln in cache.read_text().splitlines() if ln.strip()]

    syms: set[str] = set()
    for url in NASDAQ_FILES:
        txt = requests.get(url, headers=UA, timeout=60).text
        df = pd.read_csv(StringIO(txt), sep="|")
        df = df[~df.iloc[:, 0].astype(str).str.contains("File Creation Time", na=False)]
        sym_col = "Symbol" if "Symbol" in df.columns else "ACT Symbol"
        name_col = "Security Name"
        etf_col = "ETF" if "ETF" in df.columns else None
        test_col = "Test Issue" if "Test Issue" in df.columns else None
        sub = df[[c for c in [sym_col, name_col, etf_col, test_col] if c]].dropna(subset=[sym_col])
        if etf_col:
            sub = sub[sub[etf_col].astype(str).str.upper() != "Y"]
        if test_col:
            sub = sub[sub[test_col].astype(str).str.upper() != "Y"]
        drop_pat = re.compile(
            r"\b(warrant|unit|right|preferred|depositary|notes?|debenture|"
            r"trust preferred|convertible|when[- ]issued|etf|etn|fund)\b", re.I)
        sub = sub[~sub[name_col].astype(str).str.contains(drop_pat, na=False)]
        for s in sub[sym_col].astype(str):
            s = s.strip().upper()
            # Suffix letters after a dot are share classes (BRK.B, keep) but
            # 5-letter NASDAQ symbols ending in W/R/U/P are derivatives.
            if len(s) == 5 and s[-1] in {"W", "R", "U", "P", "Q"}:
                continue
            if not re.fullmatch(r"[A-Z]{1,5}(\.[A-Z])?", s):
                continue
            syms.add(yf_symbol(s))

    out = sorted(syms)
    cache.write_text("\n".join(out))
    return out


# ---------------------------------------------------------------------------
# Shares outstanding -> market cap
# ---------------------------------------------------------------------------
def _fetch_shares_one(ticker: str, start: str, end: str) -> pd.Series | None:
    import yfinance as yf
    try:
        s = yf.Ticker(ticker).get_shares_full(start=start, end=end)
        if s is None or len(s) == 0:
            raise ValueError("empty")
        s = pd.Series(s).astype("float64")
        s.index = pd.to_datetime(s.index).tz_localize(None).normalize()
        return s[~s.index.duplicated(keep="last")].sort_index()
    except Exception:
        try:
            info = yf.Ticker(ticker).get_info()
            n = info.get("sharesOutstanding")
            if n:
                # Current count applied backwards.  Flagged as such by the
                # single-element index: callers see cap_source == shares_current.
                return pd.Series([float(n)], index=[pd.Timestamp(end)])
        except Exception:
            pass
    return None


def fetch_shares(tickers: Sequence[str], start: str, end: str,
                 *, workers: int = 8, verbose: bool = True) -> dict[str, pd.Series]:
    """Resumable, cached share-count download.  One parquet per ticker."""
    SHARES_DIR.mkdir(parents=True, exist_ok=True)
    missing_file = SHARES_DIR / "_missing.txt"
    known_missing = ({ln.strip() for ln in missing_file.read_text().splitlines()}
                     if missing_file.exists() else set())

    def path(t: str) -> Path:
        return SHARES_DIR / f"{t.replace('.', '-')}.parquet"

    todo = [t for t in tickers if not path(t).exists() and t not in known_missing]
    if verbose and todo:
        print(f"[universe] fetching share counts for {len(todo)} names "
              f"(cached: {len(tickers) - len(todo)})")

    failed: list[str] = []
    if todo:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for i, (t, s) in enumerate(
                    zip(todo, pool.map(lambda t: _fetch_shares_one(t, start, end), todo))):
                if s is None:
                    failed.append(t)
                else:
                    s.to_frame("shares").to_parquet(path(t))
                if verbose and (i + 1) % 250 == 0:
                    print(f"[universe]   {i + 1}/{len(todo)}")
        if failed:
            with missing_file.open("a") as fh:
                fh.write("\n".join(failed) + "\n")

    out: dict[str, pd.Series] = {}
    for t in tickers:
        p = path(t)
        if p.exists():
            out[t] = pd.read_parquet(p)["shares"]
    return out


def market_cap_panel(panel: Panel, mode: str = "auto", *,
                     start: str | None = None, verbose: bool = True
                     ) -> tuple[pd.DataFrame, str]:
    """Market cap frame aligned to ``panel``, plus the source label.

    ``mode``:
      ``"full"``    historical share counts (point in time where available)
      ``"proxy"``   no share data; rank by 60-day median dollar volume instead
      ``"auto"``    try full, fall back to proxy if coverage is under 40%
    """
    if mode == "proxy":
        proxy = panel.dollar_volume.rolling(60, min_periods=20).median()
        return proxy, "dollar_volume_proxy"

    start = start or str(panel.dates[0].date())
    end = str(panel.dates[-1].date())
    shares = fetch_shares(list(panel.tickers), start, end, verbose=verbose)
    coverage = len(shares) / max(1, len(panel.tickers))
    if verbose:
        print(f"[universe] share-count coverage: {coverage:.0%}")
    if not shares or (mode == "auto" and coverage < 0.40):
        if verbose:
            print("[universe] coverage too low; using dollar-volume proxy ranking")
        proxy = panel.dollar_volume.rolling(60, min_periods=20).median()
        return proxy, "dollar_volume_proxy"

    frame = pd.DataFrame(index=panel.dates, columns=panel.tickers, dtype="float64")
    historical = 0
    for t, s in shares.items():
        if t not in frame.columns:
            continue
        aligned = s.reindex(frame.index.union(s.index)).ffill().reindex(frame.index)
        if len(s) > 1:
            historical += 1
        else:
            aligned = aligned.bfill()      # single current value, applied backwards
        frame[t] = aligned
    cap = frame * panel.raw_close
    src = "shares_full" if historical >= 0.5 * len(shares) else "shares_current"
    return cap, src


# ---------------------------------------------------------------------------
# Eligibility
# ---------------------------------------------------------------------------
@dataclass
class UniverseBuild:
    eligible: pd.DataFrame          # bool, dates x tickers
    notes: dict = field(default_factory=dict)

    def counts(self) -> pd.Series:
        return self.eligible.sum(axis=1)


def build_universe(panel: Panel, spec: UniverseSpec, cfg: BacktestConfig,
                   *, cap: pd.DataFrame | None = None, cap_source: str = "unknown",
                   sp500: pd.DataFrame | None = None, sp500_is_pit: bool = False
                   ) -> UniverseBuild:
    """Daily eligibility mask for ``spec``.

    Filters, in order: base membership (S&P 500 PIT, or market-cap rank band),
    minimum price on the *raw* close, 20-day median dollar volume band, and a
    minimum history requirement so that newly listed names are not ranked on
    three days of data.
    """
    dates, tickers = panel.dates, panel.tickers
    notes: dict = {"universe": spec.name, "label": spec.label,
                   "cap_source": cap_source, "membership_is_pit": sp500_is_pit}

    if spec.use_sp500_membership and sp500 is not None:
        base = sp500.reindex(index=dates, columns=tickers).fillna(False).astype(bool)
        notes["base_membership"] = "sp500_point_in_time" if sp500_is_pit else "sp500_snapshot"
    else:
        if cap is None:
            raise ValueError("market-cap ranking requested but no cap frame supplied")
        rank = cap.rank(axis=1, ascending=False, method="first")
        base = (rank >= spec.cap_rank_lo) & (rank <= spec.cap_rank_hi)
        notes["base_membership"] = f"cap_rank_{spec.cap_rank_lo}_{spec.cap_rank_hi}"
        notes["membership_is_pit"] = cap_source == "shares_full"

    price_ok = panel.raw_close >= spec.min_price
    adv = panel.adv_dollar
    liq_ok = adv >= spec.min_dollar_volume
    if spec.max_dollar_volume is not None:
        liq_ok &= adv <= spec.max_dollar_volume

    history = panel.adj_close.notna().cumsum()
    hist_ok = history >= cfg.min_history

    eligible = base & price_ok.fillna(False) & liq_ok.fillna(False) & hist_ok

    # When the universe comes out empty, say which filter emptied it. The
    # usual cause is a truncated candidate list: a cap-rank band of
    # 1000-3000 selects nothing from 900 downloaded names.
    stages = {
        "base_membership": float(base.sum(axis=1).mean()),
        "+ price": float((base & price_ok.fillna(False)).sum(axis=1).mean()),
        "+ dollar volume band": float(
            (base & price_ok.fillna(False) & liq_ok.fillna(False)).sum(axis=1).mean()),
        "+ min history": float(eligible.sum(axis=1).mean()),
    }
    notes["filter_funnel_mean_names_per_day"] = stages
    if stages["+ min history"] < 4:
        n_ranked = int(cap.notna().sum(axis=1).mean()) if cap is not None else 0
        print(f"[universe] universe {spec.name} is empty after filtering. "
              f"Mean names surviving each stage: {stages}. "
              f"Names with a usable cap/rank value per day: {n_ranked}"
              + (f" -- fewer than the requested rank band "
                 f"{spec.cap_rank_lo}-{spec.cap_rank_hi}, so the candidate "
                 f"list is too short (raise or drop --max-tickers)."
                 if n_ranked and n_ranked < spec.cap_rank_lo else ""))

    notes["mean_daily_count"] = float(eligible.sum(axis=1).mean())
    notes["min_daily_count"] = int(eligible.sum(axis=1).min())
    notes["filters"] = {
        "min_price": spec.min_price,
        "min_dollar_volume": spec.min_dollar_volume,
        "max_dollar_volume": spec.max_dollar_volume,
        "min_history_days": cfg.min_history,
    }
    return UniverseBuild(eligible=eligible, notes=notes)


def save_notes(notes: dict, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(notes, indent=2, default=str))
