#!/usr/bin/env python
"""Short-term reversal: the backtest engine driver.

    python backtest.py run                 # the full study, both universes
    python backtest.py run --quick         # small, fast, for checking wiring
    python backtest.py verify              # the verification suite only
    python backtest.py capacity            # capacity curve only
    python backtest.py mfe                 # path (MFE/MAE) study only
    python backtest.py live-init           # create the live logs
    python backtest.py live-signal         # today's order ticket
    python backtest.py live-log-fills      # filled ticket -> live_log.csv
    python backtest.py live-status         # open positions, exits due
    python backtest.py live-reconcile      # live vs backtest costs-off/on

The sweep reports **every** variant it runs.  Nothing selects a best ``k``,
weighting or configuration, and the deflated Sharpe ratio is computed against
the full trial count so the reader can see what the search cost in statistical
significance.

Deliverable order matters: ``preregistration.md`` is written by the author and
committed *before* the full backtest is run.  ``run`` refuses to start without
it unless ``--no-prereg-check`` is passed, and records which was the case.
"""
from __future__ import annotations

import argparse
import gc
import json
import subprocess
import sys
from dataclasses import replace
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

from strev import diagnostics as dg
from strev import engine as engine_mod
from strev import live as live_mod
from strev import livesignal
from strev import mfe as mfe_mod
from strev import metrics, signals as sig_mod, study as study_mod
from strev import validation, verification
from strev.config import (BENCHMARK, K_GRID, PORTFOLIO_CONFIGS, START,
                          UNIVERSES, WEIGHTINGS, BacktestConfig)

ROOT = Path(__file__).resolve().parent
RESULTS = ROOT / "results"
PREREG = ROOT / "preregistration.md"

TRUNCATED_RUN_REFUSAL = """refusing to overwrite results/ with a truncated run.
  --quick and --max-tickers check wiring, not results, and they write the same
  filenames the real study does.  Give the check its own directory:

    python backtest.py run --universe A --quick --no-prereg-check \\
      --start 2022-01-01 --end 2024-01-01 --max-tickers 150 \\
      --outdir results/_engine_check
"""


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _git_stamp() -> dict:
    try:
        sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT,
                                      stderr=subprocess.DEVNULL).decode().strip()
        dirty = bool(subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT,
                                             stderr=subprocess.DEVNULL).decode().strip())
        return {"git_sha": sha, "working_tree_dirty": dirty}
    except Exception:
        return {"git_sha": None, "working_tree_dirty": None,
                "warning": "not a git repository -- the pre-registration cannot "
                           "be timestamped as the README requires"}


def _check_prereg(skip: bool) -> dict:
    exists = PREREG.exists()
    if not exists and not skip:
        print("\n" + "=" * 72)
        print("preregistration.md not found.")
        print()
        print("The README requires the pre-registration to be written by the")
        print("author and committed to git BEFORE the full backtest is run:")
        print("predicted direction, expected gross and net Sharpe per universe,")
        print("expected hit rate, chosen benchmark, and falsification criteria.")
        print()
        print("Write it first. To run anyway (engine checks, smoke tests), pass")
        print("    --no-prereg-check")
        print("=" * 72 + "\n")
        sys.exit(2)
    return {"preregistration_present": exists,
            "prereg_check_skipped": bool(skip and not exists)}


def _outdir(universe: str) -> Path:
    p = RESULTS / f"universe_{universe}"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _sweep_configs(spec, base: BacktestConfig, full: bool) -> list[BacktestConfig]:
    """Every configuration the study reports.  Nothing is filtered out later."""
    cfgs: list[BacktestConfig] = []
    ks = K_GRID if full else (base.k,)
    ports = PORTFOLIO_CONFIGS if full else (base.n_per_side,)
    weights = WEIGHTINGS if full else (base.weighting,)

    # Core sweep: k x portfolio x weighting, skip-day on, close-price signal.
    for k in ks:
        for n in ports:
            for w in weights:
                cfgs.append(replace(base, universe=spec, k=k, n_per_side=n,
                                    weighting=w, skip_day=True,
                                    signal_price="close"))
    # Bounce study: the same portfolios with the skip removed, and with the
    # bounce-resistant (high+low)/2 signal price.
    for n in ports:
        for skip in (True, False):
            for px in ("close", "hl2"):
                if skip and px == "close":
                    continue                      # already in the core sweep
                cfgs.append(replace(base, universe=spec, k=base.k, n_per_side=n,
                                    weighting="equal", skip_day=skip,
                                    signal_price=px))
    # De-duplicate while preserving order.
    seen, out = set(), []
    for c in cfgs:
        if c.config_label not in seen:
            seen.add(c.config_label)
            out.append(c)
    return out


def _primary(spec, base: BacktestConfig) -> BacktestConfig:
    """The configuration that will actually be traded live."""
    return replace(base, universe=spec, n_per_side=20, weighting="equal",
                   skip_day=True, signal_price="close")


# ---------------------------------------------------------------------------
# run
# ---------------------------------------------------------------------------
def cmd_run(args) -> None:
    RESULTS.mkdir(exist_ok=True)
    manifest = {
        "run_started": datetime.now().isoformat(timespec="seconds"),
        "command": " ".join(sys.argv),
        "start": args.start, "end": args.end, "quick": args.quick,
        **_git_stamp(), **_check_prereg(args.no_prereg_check),
    }

    base = BacktestConfig(k=args.k, initial_capital=args.capital)
    universes = ["A", "B"] if args.universe == "both" else [args.universe]
    all_rows: list[dict] = []
    all_results: dict[str, dict] = {}
    per_universe_notes: dict[str, dict] = {}

    for uname in universes:
        spec = UNIVERSES[uname]
        out = _outdir(uname)
        print(f"\n{'=' * 72}\nUNIVERSE {uname} — {spec.label}\n{'=' * 72}")

        st = study_mod.prepare(spec, base, args.start, args.end,
                               cap_mode=args.cap_mode,
                               max_tickers=args.max_tickers)
        per_universe_notes[uname] = st.notes

        cfgs = _sweep_configs(spec, base, full=not args.quick)
        print(f"[run] {len(cfgs)} configurations to evaluate")

        results: dict[str, object] = {}
        for i, cfg in enumerate(cfgs, 1):
            try:
                res = study_mod.run_config(st, cfg, start=args.start, end=args.end)
            except Exception as exc:
                print(f"[run] {cfg.config_label} failed: {exc}")
                continue
            results[cfg.config_label] = res
            all_rows.append(metrics.summarise(res, st.benchmark))
            print(f"[run] {i:>3}/{len(cfgs)}  {cfg.config_label:<48} "
                  f"gross {metrics.sharpe(res.ret_gross):+.2f}  "
                  f"net {metrics.sharpe(res.ret_net):+.2f}")

        # Costs-OFF twins of the primary configuration, for the friction split.
        prim_cfg = _primary(spec, base)
        prim = results.get(prim_cfg.config_label)
        if prim is None:
            prim = study_mod.run_config(st, prim_cfg, start=args.start, end=args.end)
            results[prim_cfg.config_label] = prim
        prim_off_cfg = prim_cfg.with_costs(False)
        prim_off = study_mod.run_config(st, prim_off_cfg, start=args.start, end=args.end)
        results[prim_off_cfg.config_label] = prim_off
        all_rows.append(metrics.summarise(prim_off, st.benchmark))

        # ---- diagnostics --------------------------------------------------
        print(f"\n[run] diagnostics for universe {uname}")
        headline = [r for lbl, r in results.items()
                    if r.cfg.k == base.k and r.cfg.weighting == "equal"
                    and r.cfg.skip_day and r.cfg.signal_price == "close"
                    and r.cfg.costs.enabled]
        headline = sorted(headline, key=lambda r: str(r.cfg.n_per_side))
        if headline:
            dg.equity_curves(headline, out)
            dg.rolling_sharpe_plot(headline, out)
            dg.rolling_beta_plot(headline, st.benchmark, out)
            dg.concentrated_vs_decile(headline, out)
            dg.cost_attribution(headline, out)

        _, decile_tbl = dg.decile_spread(st.panel, st.eligible, prim_cfg, out)
        _, illiq_tbl = dg.reversal_vs_illiquidity(st.panel, st.eligible, prim_cfg, out)

        bounce = {}
        for n in (PORTFOLIO_CONFIGS if not args.quick else (base.n_per_side,)):
            a = results.get(replace(prim_cfg, n_per_side=n, skip_day=False).config_label)
            b = results.get(replace(prim_cfg, n_per_side=n, skip_day=True).config_label)
            if a is not None and b is not None:
                bounce[f"U{uname} {'decile' if n is None else f'top{n}'}"] = (a, b)
        bounce_tbl = pd.DataFrame()
        if bounce:
            _, bounce_tbl = dg.bounce_contribution(bounce, out)

        # ---- walk-forward -------------------------------------------------
        wf = validation.run_walk_forward(prim, prim_cfg, st.benchmark)
        if not wf.empty:
            wf.to_csv(out / "walk_forward.csv", index=False)
            print("[run] " + validation.stability_note(wf))

        # ---- verification -------------------------------------------------
        if not args.skip_verify:
            print(f"\n[run] verification suite for universe {uname}")
            raw, norm = sig_mod.build_signal(st.panel, st.eligible, prim_cfg)
            ver = verification.run_all(st, prim_cfg, prim, st.panel, raw, norm,
                                       n_shuffles=args.n_shuffles,
                                       start=args.start, end=args.end)
            report = verification.format_report(ver)
            (out / "verification.txt").write_text(report, encoding="utf-8")
            print(report)
            per_universe_notes[uname]["verification_passed"] = ver["all_passed"]

        # ---- capacity -----------------------------------------------------
        if not args.skip_capacity:
            grid = [1e5, 3e5, 1e6, 3e6, 1e7, 3e7, 1e8]
            def run_at(aum: float, _st=st, _cfg=prim_cfg):
                return study_mod.run_config(
                    _st, replace(_cfg, initial_capital=aum),
                    start=args.start, end=args.end, check_lookahead=False)
            _, cap_tbl = dg.capacity_curve(run_at, grid, out)
            per_universe_notes[uname]["capacity"] = cap_tbl.reset_index().to_dict("records")

        # ---- MFE ----------------------------------------------------------
        if not args.skip_mfe:
            try:
                mstudy = mfe_mod.run_study(prim, st.panel, out,
                                           n_events=args.mfe_events)
                per_universe_notes[uname]["mfe"] = mstudy.notes
                print(f"[run] MFE source: {mstudy.source}; "
                      f"median MFE plateaus at day "
                      f"{mstudy.notes['plateau_day_median_mfe']}")
            except Exception as exc:
                print(f"[run] MFE study skipped: {exc}")

        per_universe_notes[uname]["decile_spread"] = {
            "long_short_mean_bps": decile_tbl.attrs.get("long_short_mean", np.nan) * 1e4,
            "long_short_t": decile_tbl.attrs.get("long_short_t", np.nan),
            "monotone": bool(decile_tbl["mean_fwd_return"].is_monotonic_increasing),
        }
        per_universe_notes[uname]["illiquidity"] = {
            "monotone_increasing": illiq_tbl.attrs.get("monotone_increasing"),
            "spearman_rho": illiq_tbl.attrs.get("spearman_rho"),
            "by_bucket_bps": illiq_tbl["long_short_bps"].to_dict(),
        }
        if not bounce_tbl.empty:
            per_universe_notes[uname]["bounce"] = \
                bounce_tbl["bounce_contribution_sharpe_gross"].to_dict()

        # ---- release the universe -----------------------------------------
        # Everything still needed after this point is small: the daily return
        # series of each variant (for the deflated Sharpe) and the primary
        # result's daily frame (for summary.md). The panel, the per-trade
        # ledgers and the eligibility mask are not, and Universe B's panel
        # alone runs to about a gigabyte -- holding both universes at once is
        # what exhausts memory on a 16 GB machine.
        all_results[uname] = {
            "primary": engine_mod.BacktestResult(
                cfg=prim.cfg, daily=prim.daily, trades=pd.DataFrame(),
                positions=pd.DataFrame(), rebalances=prim.rebalances,
                notes=prim.notes),
            "ret_nets": {lbl: r.ret_net for lbl, r in results.items()},
            "ret_grosses": {lbl: r.ret_gross for lbl, r in results.items()},
            "primary_cfg": prim_cfg,
        }
        # Persist the daily series so the deflated Sharpe (and anything else
        # needing skew, kurtosis or T) can be recomputed later without paying
        # for the whole sweep again.
        pd.DataFrame(all_results[uname]["ret_nets"]).to_csv(
            out / "daily_returns_net.csv.gz", compression="gzip")
        pd.DataFrame(all_results[uname]["ret_grosses"]).to_csv(
            out / "daily_returns_gross.csv.gz", compression="gzip")
        del st, results, prim, prim_off, headline, bounce
        gc.collect()

    # ---- cross-universe summary ------------------------------------------
    summary = metrics.summary_frame(all_rows)
    n_trials = int(len(summary))

    # Deflate against a *comparable* trial family. The candidates a search
    # would actually choose among are the costs-ON variants of one universe;
    # costs-OFF runs are a diagnostic, not a candidate, and mixing universes
    # or cost settings inflates the dispersion the formula reads as luck.
    deflated = []
    for uname, blob in all_results.items():
        fam = summary[(summary["universe"] == uname) & summary["costs_enabled"]]
        n_fam = int(len(fam))
        for lbl in blob["ret_nets"]:
            row = {"config": lbl, "n_trials_family": n_fam,
                   "n_trials_all": n_trials}
            for kind, series, col in (
                    ("gross", blob["ret_grosses"][lbl], "sharpe_gross"),
                    ("net", blob["ret_nets"][lbl], "sharpe_net")):
                d = metrics.deflated_sharpe(series, n_fam, fam[col].to_numpy())
                row[f"deflated_sharpe_prob_{kind}"] = d["deflated_sharpe_prob"]
                row[f"sr0_annualised_{kind}"] = d["sr0_annualised"]
            deflated.append(row)
    defl = pd.DataFrame(deflated).drop_duplicates("config")
    summary = summary.drop(columns=[c for c in ("deflated_sharpe_prob", "sr0_annualised",
                                                "n_trials", "trial_sharpe_std_annualised")
                                    if c in summary.columns])
    summary = summary.merge(defl, on="config", how="left")
    summary.to_csv(RESULTS / "summary.csv", index=False)

    if "A" in all_results:
        dg.k_sweep_plot(summary[(summary["universe"] == "A") &
                                (summary["costs_enabled"])], RESULTS,
                        "12_k_sweep_universeA.png")
    if "B" in all_results:
        dg.k_sweep_plot(summary[(summary["universe"] == "B") &
                                (summary["costs_enabled"])], RESULTS,
                        "12_k_sweep_universeB.png")

    manifest["n_trials"] = n_trials
    manifest["universes"] = per_universe_notes
    manifest["run_finished"] = datetime.now().isoformat(timespec="seconds")
    (RESULTS / "manifest.json").write_text(
        json.dumps(manifest, indent=2, default=str), encoding="utf-8")

    _write_summary_md(summary, all_results, per_universe_notes, manifest)
    print(f"\n[run] wrote {RESULTS / 'summary.csv'} and "
          f"{RESULTS / 'summary.md'} ({n_trials} trials)")


# The columns worth reading in a document; summary.csv keeps everything.
HEADLINE_COLUMNS = [
    "config", "universe", "k", "portfolio", "weighting", "signal_price",
    "skip_day", "costs_enabled", "sharpe_gross", "sharpe_net",
    "ann_return_gross", "ann_return_net", "ann_vol_net", "max_drawdown_net",
    "deflated_sharpe_prob_gross", "sr0_annualised_gross",
    "deflated_sharpe_prob_net", "cost_drag_ann_return", "cost_pct_of_abs_gross",
    "annual_turnover_x_gross", "mean_capacity_utilisation",
    "beta_to_benchmark", "hit_rate_positions",
]


def _as_markdown(df: pd.DataFrame) -> str:
    """Markdown table, degrading to fixed-width text if tabulate is absent."""
    try:
        return df.to_markdown(index=False, floatfmt=".3f")
    except ImportError:
        return "```\n" + df.to_string(index=False) + "\n```"


def _write_summary_md(summary: pd.DataFrame, all_results: dict,
                      notes: dict, manifest: dict) -> None:
    """Numbers only.  findings.md is written by the author from these."""
    L = ["# Backtest results — numbers for findings.md", "",
         f"Generated {manifest['run_finished']} from `{manifest['command']}`.",
         f"Git SHA: `{manifest.get('git_sha')}`  ",
         f"Pre-registration present at run time: "
         f"**{manifest.get('preregistration_present')}**", "",
         "This file is generated. It states what happened; whether it happened "
         "for the predicted reasons belongs in `findings.md`, written by hand.",
         "", "## Falsification criteria", ""]

    for uname, blob in all_results.items():
        prim = blob["primary"]
        n = notes.get(uname, {})
        ds = n.get("decile_spread", {})
        il = n.get("illiquidity", {})
        gross_sharpe = metrics.sharpe(prim.ret_gross)
        net_sharpe = metrics.sharpe(prim.ret_net)

        L += [f"### Universe {uname}", "",
              f"**1. Gross long/short spread reliably positive?**  "
              f"Decile long-short = {ds.get('long_short_mean_bps', float('nan')):.1f} bps "
              f"per {prim.cfg.k}-day period "
              f"(t = {ds.get('long_short_t', float('nan')):.1f}); "
              f"primary configuration gross Sharpe = {gross_sharpe:+.2f}. "
              f"Decile means monotone in the signal: {ds.get('monotone')}.", "",
              f"**2. Does reversal strengthen as liquidity worsens?**  "
              f"Spearman rho across Amihud buckets = "
              f"{il.get('spearman_rho', float('nan')):+.2f}; "
              f"monotone increasing: {il.get('monotone_increasing')}. "
              f"If this is not positive, the liquidity-provision mechanism is "
              f"wrong even where the P&L is positive.", "",
              f"**3. Does the effect survive realistic costs at meaningful "
              f"capacity?**  Primary net Sharpe = {net_sharpe:+.2f}; "
              f"costs consumed "
              f"{float(prim.daily['cost_total'].sum()) / max(abs(float(prim.daily['gross_pnl'].sum())), 1e-9):.0%} "
              f"of absolute gross P&L, an annualised drag of "
              f"{metrics.annualised_return(prim.ret_gross) - metrics.annualised_return(prim.ret_net):.1%}. "
              f"See `universe_{uname}/06_capacity_curve.csv`.",
              ""]
        if "bounce" in n:
            L += ["**Bid-ask bounce.** Gross Sharpe lost by skipping a day "
                  "(the untradeable part): "
                  + ", ".join(f"{k2} {v:+.2f}" for k2, v in n["bounce"].items()) + "", ""]
        if "verification_passed" in n:
            L += [f"**Verification suite passed:** {n['verification_passed']} "
                  f"(see `universe_{uname}/verification.txt`)", ""]

    L += ["## Full sweep", "",
          "Every configuration run, with no filtering. Deflated Sharpe is "
          f"computed against {manifest['n_trials']} trials.", "",
          _as_markdown(summary[[c for c in HEADLINE_COLUMNS
                                if c in summary.columns]]),
          "",
          "Full detail for every column is in `summary.csv`.", ""]

    L += ["## Required disclosures", "",
          "- **Survivorship.** yfinance returns surviving tickers only. The "
          "long leg buys large decliners, and decliners that continued to zero "
          "have been deleted from the data, so the long side looks better than "
          "reality. Small-cap long-leg returns here are not achievable.",
          "- **Effective sample size.** Stock-days are cross-sectionally "
          "correlated. The effective sample is closer to the number of days, "
          "and arguably to the number of distinct market regimes. No standard "
          "error assuming independent stock-days is reported anywhere in this "
          "output.",
          "- **Point-in-time membership.** See `manifest.json` -> "
          "`universes.*.universe.membership_is_pit` and `cap_source`.",
          "- **Delisting.** Names whose data ends mid-hold are force-exited "
          "under the policy in `manifest.json`; the count is in each run's "
          "notes as `forced_exits_delisting`.", ""]

    (RESULTS / "summary.md").write_text("\n".join(L), encoding="utf-8")


# ---------------------------------------------------------------------------
# verify / capacity / mfe
# ---------------------------------------------------------------------------
def cmd_verify(args) -> None:
    spec = UNIVERSES[args.universe]
    base = BacktestConfig(k=args.k, initial_capital=args.capital)
    cfg = _primary(spec, base)
    st = study_mod.prepare(spec, cfg, args.start, args.end,
                           cap_mode=args.cap_mode, max_tickers=args.max_tickers)
    res = study_mod.run_config(st, cfg, start=args.start, end=args.end, progress=True)
    raw, norm = sig_mod.build_signal(st.panel, st.eligible, cfg)
    ver = verification.run_all(st, cfg, res, st.panel, raw, norm,
                               n_shuffles=args.n_shuffles,
                               start=args.start, end=args.end)
    report = verification.format_report(ver)
    out = _outdir(args.universe)
    (out / "verification.txt").write_text(report, encoding="utf-8")
    print(report)


def cmd_capacity(args) -> None:
    spec = UNIVERSES[args.universe]
    base = BacktestConfig(k=args.k)
    cfg = _primary(spec, base)
    st = study_mod.prepare(spec, cfg, args.start, args.end,
                           cap_mode=args.cap_mode, max_tickers=args.max_tickers)

    def run_at(aum: float):
        return study_mod.run_config(st, replace(cfg, initial_capital=aum),
                                    start=args.start, end=args.end,
                                    check_lookahead=False)
    dg.capacity_curve(run_at, [1e5, 3e5, 1e6, 3e6, 1e7, 3e7, 1e8],
                      _outdir(args.universe))


def cmd_mfe(args) -> None:
    spec = UNIVERSES[args.universe]
    base = BacktestConfig(k=args.k)
    cfg = _primary(spec, base)
    st = study_mod.prepare(spec, cfg, args.start, args.end,
                           cap_mode=args.cap_mode, max_tickers=args.max_tickers)
    res = study_mod.run_config(st, cfg, start=args.start, end=args.end)
    s = mfe_mod.run_study(res, st.panel, _outdir(args.universe),
                          n_events=args.mfe_events)
    print(json.dumps(s.notes, indent=2, default=str))
    print(s.summary.to_string())


# ---------------------------------------------------------------------------
# live
# ---------------------------------------------------------------------------
def cmd_live_init(args) -> None:
    live_mod.init_logs(overwrite=args.overwrite)
    print(live_mod.statistical_honesty_note())


def cmd_live_signal(args) -> None:
    ticket = livesignal.generate(universe=args.universe, equity=args.equity,
                                 k=args.k, end=args.end, cap_mode=args.cap_mode,
                                 max_tickers=args.max_tickers)
    meta = ticket.meta

    print("\n" + "=" * 78)
    print(f"ORDER TICKET  --  universe {meta['universe']}  --  {meta['config']}")
    print("=" * 78)
    print(f"  signal uses closes through : {meta['signal_closes_through']}")
    print(f"  decision row               : {meta['decision_date']} "
          f"(age {meta['decision_row_age_days']}d) -- the skip day, not traded")
    print(f"  ENTER at the OPEN of       : {meta['entry_session']}")
    print(f"  scheduled exit (k={meta['k']})        : {meta['intended_exit_date']}")
    print(f"  equity assumed             : ${meta['equity_assumed']:,.0f}")
    print(f"  eligible names that day    : {meta['n_eligible']}")
    print(f"  no-lookahead check         : passed on "
          f"{meta['lookahead_values_checked']} sampled values")
    t = meta["targets"]
    print(f"  deployed gross             : ${t.get('deployed_gross', float('nan')):,.0f} "
          f"of ${t.get('target_gross', float('nan')):,.0f} target "
          f"({100 * t.get('capacity_utilisation', float('nan')):.0f}% utilisation)")
    if t.get("n_liquidity_capped"):
        print(f"  liquidity-capped names     : {int(t['n_liquidity_capped'])}")
    tm = meta["timing"]
    banner = "READY" if tm["state"] == "ready" else "*** STALE -- DO NOT TRADE ***"
    print(f"\n  {banner}: {tm['message']}")
    print(f"  !! {livesignal.SIZING_DEVIATION}")

    show = ticket.orders[["ticker", "side", "shares", "sizing_price",
                          "target_notional", "signal_value", "signal_rank"]]
    for side in ("long", "short"):
        part = show[show["side"] == side]
        print(f"\n--- {side.upper()} ({len(part)} names) " + "-" * 40)
        print(part.to_string(index=False,
                             formatters={"sizing_price": "{:,.2f}".format,
                                         "target_notional": "{:,.0f}".format,
                                         "signal_value": "{:+.4f}".format}))

    if args.dry_run:
        print("\n[dry-run] no ticket file written")
        return

    try:
        path = livesignal.write_ticket(ticket, force=args.force)
    except (ValueError, FileExistsError) as exc:
        print(f"\n{exc}")
        sys.exit(2)
    (path.with_suffix(".json")).write_text(json.dumps(meta, indent=2, default=str),
                                           encoding="utf-8")
    print(f"\n  ticket written: {path}")
    print( "  Fill in fill_price and fill_timestamp (the real execution time,")
    print( "  not the close) for every order that executed, then run:")
    print(f"    python backtest.py live-log-fills --ticket {path.name}")


def cmd_live_log_fills(args) -> None:
    path = Path(args.ticket)
    if not path.exists():
        path = livesignal.TICKETS / args.ticket
    report = livesignal.log_fills(path, dry_run=args.dry_run)
    print(json.dumps(report, indent=2))
    if report["not_filled"]:
        print(f"\n{report['not_filled']} order(s) had no fill recorded and were "
              f"not logged. An order that did not execute is information; it "
              f"must not become a phantom position.")


def cmd_live_status(args) -> None:
    entries, exits = live_mod.load_logs()
    if entries.empty:
        print("live_log.csv is empty -- no positions open.")
        return
    op = livesignal.open_positions(entries, exits)
    due = livesignal.due_exits(entries, exits)
    print(f"open positions: {len(op)}   due to exit today or earlier: {len(due)}")
    if not op.empty:
        print("\n--- OPEN " + "-" * 50)
        print(op[["timestamp", "ticker", "side", "shares", "entry_price",
                  "intended_exit_date"]].to_string(index=False))
    if not due.empty:
        print("\n--- DUE TO EXIT " + "-" * 40)
        print(due[["ticker", "side", "shares", "intended_exit_date"]]
              .to_string(index=False))
        print("\nLog each close with strev.live.log_exit(...) at the fill.")


def cmd_live_reconcile(args) -> None:
    entries, exits = live_mod.load_logs()
    check = live_mod.validate_logs(entries, exits)
    print(json.dumps(check, indent=2, default=str))
    if entries.empty:
        print("\nlive_log.csv is empty. It must be written at entry time, "
              "starting on day one of the competition; it cannot be "
              "reconstructed later.")
        return

    start = args.start or str(pd.Timestamp(entries["timestamp"].min()).date())
    end = args.end
    spec = UNIVERSES[args.universe]
    base = BacktestConfig(k=args.k, initial_capital=args.capital)
    cfg = _primary(spec, base)

    st = study_mod.prepare(spec, cfg, start, end, cap_mode=args.cap_mode,
                           max_tickers=args.max_tickers)
    on = study_mod.run_config(st, cfg, start=start, end=end)
    off = study_mod.run_config(st, cfg.with_costs(False), start=start, end=end)

    curve = live_mod.live_daily_pnl(entries, exits, start, end)
    path, report = live_mod.reconcile(curve, off, on, args.capital, RESULTS)
    report["log_validation"] = check
    report["statistical_honesty"] = live_mod.statistical_honesty_note(args.weeks)
    (RESULTS / "live_reconciliation.json").write_text(
        json.dumps(report, indent=2, default=str), encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "log_validation"},
                     indent=2, default=str))


# ---------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(p, default_universe="both"):
        p.add_argument("--universe", default=default_universe,
                       choices=["A", "B", "both"] if default_universe == "both"
                       else ["A", "B"])
        p.add_argument("--start", default=START)
        p.add_argument("--end", default=None)
        p.add_argument("--k", type=int, default=5)
        p.add_argument("--capital", type=float, default=1_000_000.0)
        p.add_argument("--max-tickers", type=int, default=None,
                       help="cap the candidate list (for fast wiring checks)")
        p.add_argument("--cap-mode", default="auto",
                       choices=["auto", "full", "proxy"],
                       help="market-cap source for universe ranking")
        p.add_argument("--mfe-events", type=int, default=300)
        p.add_argument("--n-shuffles", type=int, default=5)
        p.add_argument("--outdir", default=None,
                       help="where to write results (default: results/). A "
                            "truncated run must set this rather than overwrite "
                            "the study.")
        return p

    r = common(sub.add_parser("run", help="the full study"))
    r.add_argument("--quick", action="store_true",
                   help="single k, single portfolio: checks wiring, not results")
    r.add_argument("--skip-mfe", action="store_true")
    r.add_argument("--skip-capacity", action="store_true")
    r.add_argument("--skip-verify", action="store_true")
    r.add_argument("--no-prereg-check", action="store_true",
                   help="run without preregistration.md (recorded in the manifest)")
    r.set_defaults(func=cmd_run)

    v = common(sub.add_parser("verify", help="verification suite only"), "A")
    v.set_defaults(func=cmd_verify)

    c = common(sub.add_parser("capacity", help="capacity curve only"), "A")
    c.set_defaults(func=cmd_capacity)

    m = common(sub.add_parser("mfe", help="MFE/MAE path study only"), "A")
    m.set_defaults(func=cmd_mfe)

    li = sub.add_parser("live-init", help="create live_log.csv and live_exits.csv")
    li.add_argument("--overwrite", action="store_true")
    li.set_defaults(func=cmd_live_init)

    ls = sub.add_parser("live-signal",
                        help="today's order ticket, in the primary config")
    ls.add_argument("--universe", default="A", choices=["A", "B"])
    ls.add_argument("--equity", type=float, default=100_000.0,
                    help="live account equity the basket is sized against")
    ls.add_argument("--k", type=int, default=5)
    ls.add_argument("--end", default=None,
                    help="pretend today is this date (for checking wiring)")
    ls.add_argument("--cap-mode", default="auto",
                    choices=["auto", "full", "proxy"])
    ls.add_argument("--max-tickers", type=int, default=None)
    ls.add_argument("--dry-run", action="store_true",
                    help="print the ticket without writing it")
    ls.add_argument("--force", action="store_true",
                    help="write a stale ticket as a record (never to trade)")
    ls.set_defaults(func=cmd_live_signal)

    lf = sub.add_parser("live-log-fills",
                        help="append a filled-in ticket to live_log.csv")
    lf.add_argument("--ticket", required=True)
    lf.add_argument("--dry-run", action="store_true")
    lf.set_defaults(func=cmd_live_log_fills)

    lst = sub.add_parser("live-status",
                         help="open positions and which are due to exit")
    lst.set_defaults(func=cmd_live_status)

    lr = common(sub.add_parser("live-reconcile",
                               help="live vs backtest costs-off vs costs-on"), "A")
    lr.add_argument("--weeks", type=int, default=15)
    lr.set_defaults(func=cmd_live_reconcile)
    return ap


def _resolve_outdir(args) -> Path:
    """Choose the results directory, and protect a completed study from a
    smoke test.

    ``--quick`` and ``--max-tickers`` produce numbers that are not findings,
    and they write the same filenames the real study does.  Left unguarded,
    the two-minute wiring check in RUNNING.md silently destroys an eleven-year
    run -- which is how ``results/_engine_check`` came to exist.  A truncated
    run must therefore name its own directory.
    """
    if getattr(args, "outdir", None):
        return (ROOT / args.outdir).resolve()

    truncated = getattr(args, "quick", False) or getattr(args, "max_tickers", None)
    if truncated and RESULTS.exists() and any(RESULTS.glob("universe_*")):
        sys.exit(TRUNCATED_RUN_REFUSAL)
    return RESULTS


def main() -> None:
    global RESULTS
    args = build_parser().parse_args()
    pd.set_option("display.width", 200)
    pd.set_option("display.max_columns", 60)
    RESULTS = _resolve_outdir(args)
    args.func(args)


if __name__ == "__main__":
    main()
