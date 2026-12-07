# Running the code

`README.md` is the specification. This file is how to execute it.

```bash
pip install -r requirements.txt
```

Python 3.11+.

---

## Order of operations

The README fixes the order and the code enforces it.

1. **Write `preregistration.md` and commit it.** The author writes this, not the
   model: predicted direction, expected gross and net Sharpe per universe,
   expected hit rate, chosen benchmark, and explicit falsification criteria.
   `backtest.py run` exits with a message if the file is absent. `--no-prereg-check`
   overrides it for engine checks and smoke tests, and the override is recorded in
   `results/manifest.json` so the record shows which runs happened before the
   pre-registration existed.

2. **Start the live log on day one of the competition.**

   ```bash
   python backtest.py live-init          # creates live_log.csv and live_exits.csv
   ```

   Log every trade at the moment of the fill, with the real intraday execution
   timestamp and the signal value at entry. Neither can be reconstructed later,
   and week-15 attribution is impossible without them.

   ```python
   from strev import live
   live.log_entry("XYZ", "long", 250, 14.31, signal_value=0.061, signal_rank=3,
                  universe="A", k_used=5, intended_exit_date="2026-09-12")
   live.log_exit("XYZ", "long", 250, 14.77, entry_timestamp="2026-09-05T10:32:00",
                 reason="scheduled")
   ```

   In practice do not hand-call `log_entry`: generate a ticket, trade it, and
   let `live-log-fills` write the rows, so `signal_value` and `signal_rank`
   are never transcribed by hand.

2b. **The daily loop.** The ticket is generated *after the close* and traded at
   the *next* open — that gap is the skip day, and it is part of the strategy,
   not latency.

   ```bash
   python backtest.py live-signal --universe A --equity 100000
   ```

   Writes `live_tickets/ticket_<entry-session>_U<A|B>.csv` plus a `.json`
   manifest, and prints the basket. The two fill columns are blank by design:

   | fill in | meaning |
   |---|---|
   | `fill_price` | the price the order actually executed at |
   | `fill_timestamp` | the real execution time, **not** the close |
   | `fill_shares` | only if the fill was partial |

   Leave both blank for an order that did not execute — it is then not logged,
   because an unfilled order must not become a phantom position.

   ```bash
   python backtest.py live-log-fills --ticket ticket_2026-09-15_UA.csv
   python backtest.py live-status          # open positions, and which exit today
   ```

   **Timing is enforced, not advised.** A ticket names one open. Run
   `live-signal` after that open has printed and it is marked `stale` and
   refuses to write: entering a day late fills at a price the backtest never
   sees, and every such trade widens the live-vs-costs-off gap that the study
   reads as the friction estimate. `--force` keeps a stale ticket as a record;
   it does not make it tradeable.

   One deviation is recorded on every ticket and in the `notes` column of every
   row it writes: the engine sizes at the price the trade prints at, which live
   is the next open and is unknown when the ticket is written, so **shares are
   sized at the last close** and the overnight gap moves the notional.

2c. **Generating the ticket on a schedule.** The evening half of the loop is
   unattended; the trading and the fill logging are not, and are not automated
   on purpose — a fill price and its true timestamp cannot be reconstructed, and
   must not be invented.

   ```powershell
   powershell -ExecutionPolicy Bypass -File scripts\register_signal_task.ps1
   powershell -ExecutionPolicy Bypass -File scripts\register_signal_task.ps1 -Equity 125000
   powershell -ExecutionPolicy Bypass -File scripts\register_signal_task.ps1 -Unregister
   ```

   Registers *STREV Daily Order Ticket*, weekdays at 17:00 Eastern — ninety
   minutes after the close, late enough for the daily bar to settle. The script
   is the source of truth for the schedule, not the Task Scheduler GUI; re-run
   it to change anything. Logs append to `logs/live-signal-YYYY-MM.log`.

   **`-Equity` is stored in the task and does not track the account.** A stale
   value mis-sizes every order in the basket, silently. Re-register when the
   account moves materially.

   Two deliberate differences from the `Gex_calc` snapshot task, both because
   the asymmetry runs the other way:

   * **The trading-day guard fails closed.** There, a missed day is a permanent
     hole in an unrepeatable dataset, so doubt proceeds. Here the same daily
     bars are still available tomorrow, while acting on doubt places real orders
     into a market that was shut. Nothing is lost by skipping.
   * **No `StartWhenAvailable`.** A catch-up run the next morning could only
     produce a ticket naming an open that has already passed, which the tool
     refuses anyway. A task that simply did not run is the more honest record.

3. **Run the study.**

   ```bash
   python backtest.py run                      # both universes, 2015 to present
   python backtest.py run --universe A         # one universe
   ```

4. **Reconcile live against the backtest**, once there are live trades:

   ```bash
   python backtest.py live-reconcile --universe A --capital 100000 --weeks 15
   ```

5. **Write `findings.md`** from `results/summary.md`, `results/manifest.json` and
   the plots. What happened is generated; whether it happened for the predicted
   reasons is not.

   Written, covering the backtest track. Its section 9 is the live comparison,
   which stays a procedure rather than a finding until `live_log.csv` has trades
   in it. Sections 3 and 14 — predictions scored against `preregistration.md`,
   and the deviations log — are the parts to read first.

---

## Individual pieces

```bash
python backtest.py verify     --universe A     # shuffle, sign flip, trace, identities
python backtest.py capacity   --universe A     # net Sharpe vs AUM, $100k to $100M
python backtest.py mfe        --universe A     # MFE/MAE path study
```

Useful flags on every command:

| flag | effect |
|---|---|
| `--start` / `--end` | date range (default 2015-01-01 to today) |
| `--max-tickers N` | cap the candidate list — for wiring checks, not results |
| `--cap-mode proxy` | skip the share-count download and rank by dollar volume (a documented deviation; recorded as `cap_source`) |
| `--quick` | one `k`, one portfolio configuration — checks wiring, not results |
| `--n-shuffles N` | seeds in the shuffle test (default 20; fewer is under-powered) |
| `--outdir DIR` | where to write results (default `results/`) |

### Ruin

A run stops when equity falls below `ruin_floor_frac` (default 1%) of starting
capital, recording the date in `manifest.json` and in each result's notes. Past
that point target positions round to zero shares and the simulated book is odd
lots whose returns are rounding noise. The halt is keyed to equity alone and
deliberately not to how many positions get filled — a thinly filled book is the
liquidity cap refusing to deploy capital, which is a capacity finding the run
must keep reporting, not a reason to stop.

A wiring check that takes about two minutes:

```bash
python backtest.py run --universe A --quick --no-prereg-check \
  --start 2022-01-01 --end 2024-01-01 --max-tickers 150 \
  --outdir results/_engine_check
```

`--outdir` is not optional here. A truncated run — anything with `--quick` or
`--max-tickers` — writes the *same filenames* the real study does, so left
unguarded a two-minute smoke test silently overwrites an eleven-year run and
leaves a `results/` directory that looks complete and is not. `backtest.py`
refuses to start such a run against the default directory once `results/` holds
a study, and prints the command above. `results/_engine_check/` is where those
runs belong; its own README says loudly that nothing in it is a finding.

---

## Data

Daily bars come from yfinance and are cached one parquet per ticker under
`data/bars/`. The first full run downloads roughly 5,500 names and takes 15-30
minutes; every run after that is free.

`data/bars/_coverage.json` records the date range each cached file was
*requested* for, and a name is refetched whenever a run asks for a wider range.
Do not delete it. Without it a file fetched for 2021-2023 is indistinguishable
from a company that only listed in 2021, and a later full-period run silently
reuses the short file — which is exactly what happened during development: a
smoke test run with `--max-tickers` truncated 929 names (AAPL among them) to a
two-year window, and the full study then built its universe from them without
complaint. If you ever suspect the cache, delete `_coverage.json` to force a
full refetch.

Point-in-time S&P 500 membership comes from a public historical-components file
cached at `data/universe/sp500_pit.csv`. Share counts for the Universe B market-cap
ranking are cached under `data/shares/`; that download is the slow one, and
`--cap-mode proxy` skips it at the cost of a weaker ranking variable.

Intraday bars for the MFE study need Alpaca free-tier credentials:

```bash
export APCA_API_KEY_ID=...
export APCA_API_SECRET_KEY=...
```

Without them the path study falls back to daily high/low bars and labels every
output `daily_bars`, which cannot resolve whether the high or the low came first.

---

## Outputs

```
results/
  summary.csv               every configuration, every statistic
  summary.md                the falsification criteria, answered, plus a headline table
  manifest.json             what was run, with what assumptions, and what was flagged
  12_k_sweep_universe*.png  the whole k surface, not the best point
  universe_A/  universe_B/
    01_equity_curves        gross and net
    03_decile_spread        average forward return by signal decile
    04_reversal_vs_illiquidity   the conditional test of the mechanism
    05_skip_vs_noskip       the bid-ask bounce contribution
    06_capacity_curve       net Sharpe vs AUM
    07_mfe_by_day           median MFE by day since entry
    08_concentrated_vs_decile    the cost of implementation constraints
    09_rolling_sharpe  10_rolling_beta  11_cost_attribution
    verification.txt        the suite, including the hand-checkable single-name trace
    walk_forward.csv        per-window out-of-sample statistics
  02_live_vs_backtest.png   live, costs-off, costs-on   (from live-reconcile)
```

Every plot writes the CSV behind it next to it.

---

## Where the code lives

| module | what it owns |
|---|---|
| `strev/config.py` | every tunable parameter, in one place |
| `strev/data.py` | download, cache, adjusted-vs-raw prices, corporate-action flags |
| `strev/universe.py` | point-in-time membership, market-cap ranking, liquidity filters |
| `strev/signals.py` | the signal, the skip day, `hl2`, the no-lookahead assertion |
| `strev/costs.py` | commission, spread, square-root impact, endogenous borrow |
| `strev/portfolio.py` | concentrated and decile targets, position and liquidity caps |
| `strev/engine.py` | the daily mark-to-market accounting loop |
| `strev/metrics.py` | statistics, deflated Sharpe, effective sample size |
| `strev/validation.py` | walk-forward windows with purge and embargo |
| `strev/verification.py` | shuffle, sign flip, single-name trace, accounting identities |
| `strev/diagnostics.py` | the plots |
| `strev/live.py` | trade logs and the live-vs-backtest reconciliation |
| `strev/mfe.py` | the path study |
