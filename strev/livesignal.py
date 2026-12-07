"""Live order generation: today's basket, built by the backtest's own code.

The live track was blocked on something the repo did not have.  ``live.py``
knows how to *log* a trade and how to reconcile the log against the backtest,
but nothing here produced the trade in the first place: to place day-one orders
an author had to hand-compute the signal, and ``log_entry`` refuses a row
without ``signal_value`` because week-15 attribution cannot be reconstructed
from prices alone.

This module closes that gap, and it does so by *calling the same functions the
engine calls* rather than reimplementing them:

    signals.build_signal   -> the identical signal, including the skip day
    portfolio.build_targets-> the identical sizing, caps and neutrality repair
    study.prepare          -> the identical universe screen

That reuse is the whole design constraint.  The project's central measurement
is live P&L against the costs-off backtest, and that comparison is only a
friction estimate if the two books hold the *same names for the same reasons*.
A live basket built by a second, parallel implementation of the rules would
make the reconciliation measure the difference between two pieces of code
instead of the difference between two cost regimes -- which is the one failure
mode that would silently invalidate the finding the project exists to produce.

Timing, restated because it is the easiest thing to get wrong by a day
(``engine._schedule`` is the authority; this matches it):

    decision row D   signal uses closes through D-1   (``.shift(1)``)
    day D            the skip day -- deliberately not traded
    open of D+1      the fill

So a ticket generated from the last cached session D is traded at the **next
session's open**, and the price that fill prints at is unknown when the ticket
is written.  See ``SIZING_DEVIATION`` below.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Optional

import numpy as np
import pandas as pd

from . import live as live_mod
from . import portfolio as pf_mod
from . import signals as sig_mod
from . import study as study_mod
from .config import UNIVERSES, BacktestConfig

ROOT = Path(__file__).resolve().parent.parent
TICKETS = ROOT / "live_tickets"

# The engine sizes a rebalance at the *boundary* price -- the print the trade
# actually happens on (``engine.py`` line ~239: ``raw_price=raw_px_row`` taken
# from the boundary row, while the signal, ADV and volatility all come from the
# decision row).  Live, that price is tomorrow's open and does not exist yet.
# The last close is the sizing proxy, so a share count here is right up to the
# overnight gap.  This is a real deviation and is recorded in the ticket, in the
# manifest, and in the notes column of every row it writes into live_log.csv.
SIZING_DEVIATION = (
    "shares sized at the last close, not the (unknown) next-session open the "
    "order fills at; overnight gap moves the notional"
)

# Enough history to warm every trailing window the eligibility screen and the
# signal need: 20-day ADV and volatility, 60 trading days of minimum history,
# and the k-day lookback.  Eighteen months is comfortably past all of them and
# keeps a live run to a fraction of the full study's download.
LIVE_LOOKBACK_DAYS = 550

ORDER_COLUMNS = [
    # generated -- do not edit
    "ticker", "side", "shares", "signal_value", "signal_rank", "universe",
    "k_used", "decision_date", "entry_session", "intended_exit_date",
    "sizing_price", "target_notional",
    # to be filled in by the trader, at the fill
    "fill_price", "fill_timestamp", "fill_shares", "notes",
]


@dataclass
class Ticket:
    orders: pd.DataFrame
    meta: dict = field(default_factory=dict)

    @property
    def n_long(self) -> int:
        return int((self.orders["side"] == "long").sum())

    @property
    def n_short(self) -> int:
        return int((self.orders["side"] == "short").sum())


# ---------------------------------------------------------------------------
# Generation
# ---------------------------------------------------------------------------
def _next_sessions(after: pd.Timestamp, n: int) -> list[pd.Timestamp]:
    """The next ``n`` weekday sessions after ``after``.

    Weekdays, not an exchange calendar: a market holiday inside the window
    shifts the real exit one session later.  ``intended_exit_date`` is a
    statement of intent that the exit log records the truth against, so an
    approximation is acceptable here -- but it is an approximation, and a
    holiday in the holding window is the reason a scheduled exit can land a day
    late without that being a deviation from the strategy.
    """
    out = pd.bdate_range(after + pd.Timedelta(days=1), periods=n)
    return list(out)


def _timing(entry_session: pd.Timestamp, now: Optional[pd.Timestamp] = None) -> dict:
    """Is this ticket still tradeable at the open it was built for?

    The ticket is only valid in the window between the close of the decision
    session and the open it names.  Generated late -- after that open has
    already printed -- entering anyway is *not* the strategy: it enters a day
    late at a price the backtest never sees, and every such trade quietly
    widens the live-vs-costs-off gap that the project reads as the friction
    estimate.  A stale ticket is therefore a hard stop, not a warning to skim.
    """
    now = now or pd.Timestamp.now()
    today = now.normalize()
    if entry_session > today:
        return {"state": "ready",
                "message": f"trade at the open of {entry_session.date()}"}
    if entry_session < today:
        return {"state": "stale",
                "message": (f"the {entry_session.date()} open has passed. Do "
                            f"not trade this ticket -- regenerate after the "
                            f"next close.")}
    # Entry session is today.  09:30 US/Eastern is the deadline; the machine
    # clock is compared naively because the platform, not this script, is the
    # authority on whether the order got in.
    opened = now.hour > 9 or (now.hour == 9 and now.minute >= 30)
    if opened:
        return {"state": "stale",
                "message": (f"today's ({entry_session.date()}) open has passed "
                            f"at {now.strftime('%H:%M')} local. Do not enter "
                            f"late -- regenerate after today's close for the "
                            f"next session.")}
    return {"state": "ready",
            "message": f"trade at TODAY's open ({entry_session.date()})"}


def generate(universe: str = "A", equity: float = 100_000.0, k: int = 5,
             *, end: Optional[str] = None, cap_mode: str = "auto",
             max_tickers: Optional[int] = None, verbose: bool = True) -> Ticket:
    """Build the order ticket for the next session, in the primary config.

    ``equity`` is the live account equity the basket is sized against -- the
    competition account, not the backtest's notional capital.
    """
    spec = UNIVERSES[universe]
    # The configuration that is actually traded live, from backtest._primary:
    # top 20 per side, equal weight, close-price signal, skip-day entry.
    cfg = BacktestConfig(universe=spec, k=k, n_per_side=20, weighting="equal",
                         skip_day=True, signal_price="close",
                         initial_capital=equity)

    end_ts = pd.Timestamp(end) if end else pd.Timestamp.today().normalize()
    start = (end_ts - pd.Timedelta(days=LIVE_LOOKBACK_DAYS)).strftime("%Y-%m-%d")

    # Fetch through *tomorrow*, not today.  yfinance treats ``end`` as
    # exclusive, so asking for today returns bars up to yesterday -- and the
    # whole point of an after-the-close run is to use the session that just
    # finished.  Asked for today, an evening run would decide on yesterday's
    # row and name an entry open that has already printed, i.e. produce a stale
    # ticket every single night.  There is no future data to leak: the extra day
    # simply makes today's bar visible once it exists.
    fetch_end = (end_ts + pd.Timedelta(days=1)).strftime("%Y-%m-%d")

    st = study_mod.prepare(spec, cfg, start, fetch_end,
                           cap_mode=cap_mode, max_tickers=max_tickers,
                           verbose=verbose)

    raw, norm = sig_mod.build_signal(st.panel, st.eligible, cfg)
    # The same structural check the study runs.  A live basket is exactly where
    # a lookahead bug would be invisible and expensive.
    n_checked = sig_mod.assert_no_lookahead(st.panel, raw, cfg.k, cfg.signal_price)

    usable = np.flatnonzero(norm.notna().any(axis=1).to_numpy())
    if usable.size == 0:
        raise ValueError("no usable signal row -- the universe screen returned "
                         "nothing tradeable over the live window")
    t_dec = int(usable[-1])
    decision_date = st.panel.dates[t_dec]
    # The signal on row t is built from closes through t-1, so the last close it
    # actually sees is one session before the decision row.  Reported separately
    # because conflating the two is the off-by-one this whole module is written
    # to avoid, and a reader checking the basket by hand needs the real date.
    closes_through = (st.panel.dates[t_dec - 1] if t_dec >= 1 else decision_date)

    raw_px_row = st.panel.raw_price("close").iloc[t_dec]
    adj_px_row = st.panel.adj_close.iloc[t_dec]
    priced = np.isfinite(raw_px_row) & (raw_px_row > 0) & np.isfinite(adj_px_row)
    elig_row = st.eligible.iloc[t_dec] & priced

    tgt = pf_mod.build_targets(
        sig_row=norm.iloc[t_dec], eligible_row=elig_row,
        raw_price=raw_px_row, adv_dollar=st.panel.adv_dollar.iloc[t_dec],
        vol_daily=st.panel.vol_daily.iloc[t_dec], equity=equity, cfg=cfg)

    if tgt.shares.empty:
        raise ValueError(f"no positions selected on {decision_date.date()}: "
                         f"{tgt.stats}")

    # Rank over the eligible cross-section, descending: rank 1 is the highest
    # signal -- the biggest recent decliner, the strongest long.  The most
    # extreme short carries the highest rank.  Stored so week-15 attribution
    # can ask whether the live winners were the high-conviction names.
    cand = norm.iloc[t_dec].where(elig_row.astype(bool)).dropna()
    rank = cand.rank(ascending=False, method="first").astype(int)

    sessions = _next_sessions(decision_date, k + 1)
    entry_session, exit_session = sessions[0], sessions[k]

    rows = []
    for tk, sh in tgt.shares.items():
        rows.append({
            "ticker": tk,
            "side": "long" if sh > 0 else "short",
            "shares": int(abs(sh)),
            "signal_value": float(cand.get(tk, np.nan)),
            "signal_rank": int(rank.get(tk, -1)),
            "universe": universe,
            "k_used": k,
            "decision_date": decision_date.date().isoformat(),
            "entry_session": entry_session.date().isoformat(),
            "intended_exit_date": exit_session.date().isoformat(),
            "sizing_price": float(raw_px_row.get(tk, np.nan)),
            "target_notional": float(abs(tgt.notional.get(tk, np.nan))),
            "fill_price": "", "fill_timestamp": "", "fill_shares": "", "notes": "",
        })

    orders = pd.DataFrame(rows, columns=ORDER_COLUMNS)
    orders = orders.sort_values(["side", "signal_rank"],
                                ascending=[True, True]).reset_index(drop=True)

    stale = (pd.Timestamp.today().normalize() - decision_date).days
    meta = {
        "timing": _timing(entry_session),
        "generated": datetime.now().isoformat(timespec="seconds"),
        "universe": universe,
        "config": cfg.config_label,
        "equity_assumed": float(equity),
        "k": k,
        "decision_date": decision_date.date().isoformat(),
        "signal_closes_through": closes_through.date().isoformat(),
        "entry_session": entry_session.date().isoformat(),
        "intended_exit_date": exit_session.date().isoformat(),
        "n_eligible": int(len(cand)),
        "n_long": int((orders["side"] == "long").sum()),
        "n_short": int((orders["side"] == "short").sum()),
        "lookahead_values_checked": int(n_checked),
        "sizing_deviation": SIZING_DEVIATION,
        "decision_row_age_days": int(stale),
        "targets": {k_: (float(v) if isinstance(v, (int, float, np.floating))
                         else v)
                    for k_, v in tgt.stats.items()},
        "universe_screen": st.notes.get("universe", {}),
    }
    return Ticket(orders=orders, meta=meta)


def write_ticket(ticket: Ticket, outdir: Path = TICKETS,
                 *, force: bool = False) -> Path:
    """Write the ticket CSV.  Refuses to overwrite an existing one.

    A ticket that has already been partly filled in is the only record of what
    was actually traded until the fills reach ``live_log.csv``; regenerating
    over the top of it would destroy exactly the data that cannot be
    reconstructed.
    """
    if ticket.meta.get("timing", {}).get("state") == "stale" and not force:
        raise ValueError(
            "refusing to write a stale ticket: "
            + ticket.meta["timing"]["message"]
            + "  (pass force=True only to keep it as a record, not to trade it)")
    outdir.mkdir(parents=True, exist_ok=True)
    path = outdir / f"ticket_{ticket.meta['entry_session']}_U{ticket.meta['universe']}.csv"
    if path.exists():
        raise FileExistsError(
            f"{path.name} already exists. If it holds fills, log them with "
            f"`live-log-fills` first; if it does not, delete it deliberately.")
    ticket.orders.to_csv(path, index=False)
    return path


# ---------------------------------------------------------------------------
# Fills -> live_log.csv
# ---------------------------------------------------------------------------
def log_fills(ticket_path: Path, *, dry_run: bool = False) -> dict:
    """Read a filled-in ticket and append its rows to ``live_log.csv``.

    Only rows with both ``fill_price`` and ``fill_timestamp`` are logged: an
    unfilled row is an order that did not execute, which is itself information
    and must not become a phantom position.  ``fill_shares`` overrides the
    generated share count when a partial fill happened.
    """
    t = pd.read_csv(ticket_path)
    missing = [c for c in ("fill_price", "fill_timestamp") if c not in t.columns]
    if missing:
        raise ValueError(f"{ticket_path.name} is missing {missing}")

    filled = t[t["fill_price"].notna() & (t["fill_price"].astype(str).str.strip() != "")
               & t["fill_timestamp"].notna()
               & (t["fill_timestamp"].astype(str).str.strip() != "")]

    filled_tickers = set(filled["ticker"].astype(str))
    skipped = [str(tk) for tk in t["ticker"].astype(str)
               if tk not in filled_tickers]

    logged: list[str] = []
    for _, r in filled.iterrows():
        shares = r.get("fill_shares")
        if pd.isna(shares) or str(shares).strip() == "":
            shares = r["shares"]
        note = str(r.get("notes") or "").strip()
        note = f"{note}; {SIZING_DEVIATION}" if note else SIZING_DEVIATION
        if not dry_run:
            live_mod.log_entry(
                ticker=str(r["ticker"]), side=str(r["side"]), shares=float(shares),
                entry_price=float(r["fill_price"]),
                signal_value=float(r["signal_value"]),
                signal_rank=int(r["signal_rank"]), universe=str(r["universe"]),
                k_used=int(r["k_used"]),
                intended_exit_date=str(r["intended_exit_date"]),
                notes=note, timestamp=str(r["fill_timestamp"]))
        logged.append(str(r["ticker"]))

    return {"ticket": ticket_path.name, "logged": len(logged),
            "not_filled": len(skipped), "not_filled_tickers": skipped,
            "dry_run": dry_run}


# ---------------------------------------------------------------------------
# Exit side
# ---------------------------------------------------------------------------
def open_positions(entries: pd.DataFrame, exits: pd.DataFrame) -> pd.DataFrame:
    """Entries with no matching exit, by (ticker, side), oldest first.

    Matching is first-in-first-out on the ticker and side, which is what the
    reconciliation assumes; a name entered twice before either leg is closed
    would need position ids, and the concentrated book does not hold one name
    twice.
    """
    if entries.empty:
        return entries
    used: dict[tuple[str, str], int] = {}
    if not exits.empty:
        for _, e in exits.iterrows():
            key = (str(e["ticker"]).upper(), str(e["side"]))
            used[key] = used.get(key, 0) + 1
    keep = []
    seen: dict[tuple[str, str], int] = {}
    for i, e in entries.sort_values("timestamp").iterrows():
        key = (str(e["ticker"]).upper(), str(e["side"]))
        seen[key] = seen.get(key, 0) + 1
        if seen[key] <= used.get(key, 0):
            continue
        keep.append(i)
    return entries.loc[keep]


def due_exits(entries: pd.DataFrame, exits: pd.DataFrame,
              asof: Optional[pd.Timestamp] = None) -> pd.DataFrame:
    """Open positions whose ``intended_exit_date`` has arrived."""
    op = open_positions(entries, exits)
    if op.empty:
        return op
    asof = asof or pd.Timestamp.today().normalize()
    due = pd.to_datetime(op["intended_exit_date"], errors="coerce") <= asof
    return op[due]
