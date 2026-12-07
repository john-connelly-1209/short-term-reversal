"""Wiring: raw tickers -> panel -> universe -> signal -> backtest result.

Everything expensive (downloads, share counts, the panel) happens once in
:func:`prepare` and is then reused across every configuration in the sweep, so
running 60 variants costs 60 engine passes and no extra network traffic.
"""
from __future__ import annotations

import gc
from dataclasses import dataclass, field
from typing import Optional, Sequence

import numpy as np
import pandas as pd

from . import data as data_mod
from . import signals as sig_mod
from . import universe as uni_mod
from .config import BENCHMARK, BacktestConfig, UniverseSpec
from .data import Panel
from .engine import BacktestResult, run_backtest


@dataclass
class Study:
    spec: UniverseSpec
    panel: Panel
    eligible: pd.DataFrame
    cap: Optional[pd.DataFrame]
    benchmark: pd.Series
    notes: dict = field(default_factory=dict)


def _universe_tickers(spec: UniverseSpec, start: str, end: str,
                      max_tickers: Optional[int], verbose: bool
                      ) -> tuple[list[str], Optional[pd.DataFrame], bool]:
    """Candidate tickers, plus the S&P membership frame when relevant."""
    cal = pd.bdate_range(start, end)
    if spec.use_sp500_membership:
        membership, is_pit, ever = uni_mod.sp500_membership(cal)
        if verbose:
            print(f"[study] S&P 500: {len(ever)} names ever a member, "
                  f"point-in-time={is_pit}")
        tickers = ever
    else:
        tickers = uni_mod.us_common_stocks()
        membership, is_pit = None, False
        if verbose:
            print(f"[study] investable US common stocks: {len(tickers)}")
    if max_tickers is not None:
        tickers = tickers[:max_tickers]
        if membership is not None:
            membership = membership[[t for t in membership.columns if t in set(tickers)]]
    return list(tickers), membership, is_pit


def prefilter_tickers(tickers: Sequence[str], spec: UniverseSpec,
                      cfg: BacktestConfig, start: str, end: str,
                      *, cap_mode: str = "auto", verbose: bool = True
                      ) -> tuple[list[str], dict]:
    """Drop names that are not eligible on *any* date, before the full panel.

    This is an exact reduction, not an approximation: a name that never passes
    the membership, price, dollar-volume and history filters can never be
    selected on any rebalance, so carrying its prices changes no result.  It
    matters because the full US common-stock list is ~5,200 names and holding
    thirteen 5,200 x 2,900 float frames in memory is roughly 1.6 GB before any
    working copies.

    The screen runs on close and volume alone -- the only fields eligibility
    depends on -- and the market-cap rank is computed over the *whole*
    candidate list first, so ranks are the ones the real universe would see.
    """
    bars = data_mod.load_bars(tickers, columns=["close", "volume"])
    if not bars:
        return list(tickers), {}

    close = pd.DataFrame({t: b["close"] for t, b in bars.items()}).sort_index()
    volume = pd.DataFrame({t: b["volume"] for t, b in bars.items()}).sort_index()
    del bars

    idx = close.index
    idx = idx[(idx >= pd.Timestamp(start)) & (idx <= pd.Timestamp(end))]
    close = close.reindex(idx).astype("float64")
    volume = volume.reindex(index=idx, columns=close.columns).astype("float64")
    close[close <= 0] = np.nan

    dv = close * volume
    adv_dollar = dv.rolling(cfg.adv_window,
                            min_periods=max(5, cfg.adv_window // 2)).median()

    # A stand-in Panel carrying only the frames build_universe reads, so the
    # screen uses the same eligibility code as the real run rather than a
    # second copy of the rules that could drift out of step with it.
    light = Panel(adj_close=close, adj_open=close, adj_high=close,
                  adj_low=close, raw_close=close, raw_open=close,
                  volume=volume, adv_dollar=adv_dollar)

    if cap_mode == "proxy":
        cap, cap_source = dv.rolling(60, min_periods=20).median(), "dollar_volume_proxy"
    else:
        cap, cap_source = uni_mod.market_cap_panel(light, cap_mode, start=start,
                                                   verbose=verbose)
    del dv

    build = uni_mod.build_universe(light, spec, cfg, cap=cap, cap_source=cap_source)
    ever = build.eligible.any(axis=0)
    keep = [t for t in close.columns if bool(ever.get(t, False))]
    notes = {"candidates": int(len(close.columns)), "ever_eligible": int(len(keep)),
             "cap_source": cap_source}
    if verbose:
        print(f"[study] prefilter: {len(keep)} of {len(close.columns)} names are "
              f"eligible on at least one date; the rest cannot be traded and "
              f"are dropped before the panel is built")
    del close, volume, adv_dollar, cap, light, build
    gc.collect()
    return keep, notes


def prepare(spec: UniverseSpec, cfg: BacktestConfig, start: str,
            end: Optional[str] = None, *, cap_mode: str = "auto",
            max_tickers: Optional[int] = None, verbose: bool = True) -> Study:
    """Download, cache, and assemble everything one universe needs."""
    end = end or pd.Timestamp.today().normalize().strftime("%Y-%m-%d")
    tickers, membership, is_pit = _universe_tickers(spec, start, end,
                                                    max_tickers, verbose)

    # Extra history before ``start`` so the 20-day rolling windows and the
    # k-day lookback are warm on the first tradeable day.
    warm_start = (pd.Timestamp(start) - pd.Timedelta(days=180)).strftime("%Y-%m-%d")
    have = data_mod.download_bars(tickers, warm_start, end, verbose=verbose)

    # Screen out names that can never be eligible before building the panel.
    # Only worth the extra pass on the wide market-cap-ranked universes; the
    # S&P list is small enough to build directly.
    prefilter_notes: dict = {}
    if not spec.use_sp500_membership and len(have) > 1500:
        have, prefilter_notes = prefilter_tickers(
            have, spec, cfg, warm_start, end, cap_mode=cap_mode, verbose=verbose)

    bars = data_mod.load_bars(have)
    if verbose:
        print(f"[study] loaded bars for {len(bars)}/{len(tickers)} tickers")

    n_bars = len(bars)
    panel = Panel.build(bars, start=warm_start, end=end,
                        vol_window=cfg.vol_window, adv_window=cfg.adv_window,
                        max_abs_daily_move=cfg.max_abs_daily_move)
    bars.clear()
    del bars
    gc.collect()
    if verbose:
        print(f"[study] panel: {panel.notes}")

    if spec.use_sp500_membership:
        cap, cap_source = uni_mod.market_cap_panel(panel, "proxy", verbose=verbose)
        cap_source = "dollar_volume_proxy (borrow size term only; "\
                     "membership is S&P 500)"
    else:
        cap, cap_source = uni_mod.market_cap_panel(panel, cap_mode,
                                                   start=warm_start, verbose=verbose)

    build = uni_mod.build_universe(panel, spec, cfg, cap=cap, cap_source=cap_source,
                                   sp500=membership, sp500_is_pit=is_pit)
    if verbose:
        print(f"[study] universe {spec.name}: {build.notes['mean_daily_count']:.0f} "
              f"eligible names/day on average")

    bench = data_mod.load_benchmark(BENCHMARK, warm_start, end)

    notes = {"panel": panel.notes, "universe": build.notes,
             "prefilter": prefilter_notes,
             "requested_tickers": len(tickers), "tickers_with_data": n_bars,
             "survivorship": ("yfinance returns surviving tickers only; delisted "
                              "and bankrupt companies are absent. The long leg "
                              "buys large decliners, so this bias is directional "
                              "and favourable. See findings.md.")}
    return Study(spec=spec, panel=panel, eligible=build.eligible, cap=cap,
                 benchmark=bench, notes=notes)


def run_config(study: Study, cfg: BacktestConfig, *, start: Optional[str] = None,
               end: Optional[str] = None, check_lookahead: bool = True,
               progress: bool = False) -> BacktestResult:
    """Build the signal for ``cfg`` and run the engine over ``[start, end]``."""
    panel, eligible = study.panel, study.eligible
    if start is not None or end is not None:
        panel = panel.slice_dates(start, end)
        eligible = eligible.reindex(panel.dates)

    raw, norm = sig_mod.build_signal(panel, eligible, cfg)
    if check_lookahead and not (cfg.shuffle_signal or cfg.flip_signal):
        n = sig_mod.assert_no_lookahead(panel, raw, cfg.k, cfg.signal_price)
        if progress:
            print(f"[study] no-lookahead check passed on {n} sampled values")

    cap = study.cap.reindex(index=panel.dates) if study.cap is not None else None
    res = run_backtest(panel, eligible, norm, cfg, sig_raw=raw, cap=cap,
                       progress=progress)
    res.notes["study"] = study.notes["universe"]
    return res
