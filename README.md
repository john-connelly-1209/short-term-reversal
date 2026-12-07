# Short-Term Reversal — Backtest and Live Study

A research project testing whether short-term cross-sectional reversal in US equities is
a real, exploitable effect, and measuring how much of it survives realistic trading costs.

Two parallel tracks:

- **Track 1 — Backtest.** Historical simulation with full cost modeling.
- **Track 2 — Live.** A 15-week paper-trading competition run with zero borrow costs.

The gap between them is the central finding. See "The core result" below.

This README is the specification. Read it fully before writing code.

---

## Context and grading

This supports a semester trading competition. The grade is based on the presentation,
not the return. **The quality and honesty of the experiment matters more than the size of
the backtested Sharpe ratio.** A result reading "this does not survive costs" is a
successful outcome.

Do not tune parameters to improve the equity curve. If you find yourself searching over
lookback windows to maximize Sharpe, stop — that is the failure mode this project exists
to expose.

---

## The hypothesis

**Mechanism.** When a stock makes a large idiosyncratic move over 1–5 days without a
corresponding fundamental change, part of that move reflects liquidity demand — an
impatient buyer or seller consuming the order book — rather than information. Market
makers and short-horizon liquidity providers absorb the imbalance and require
compensation for doing so. As inventory is worked off over subsequent days, price
partially reverts.

**Prediction.** Stocks in the top decile of trailing 1–5 day return underperform stocks
in the bottom decile over the subsequent 1–5 days.

**Why it persists despite being well known.** The effect concentrates in small, illiquid
names where compensation for liquidity provision is largest. Those are exactly the names
with wide spreads, high market impact, and expensive or unavailable short borrow. This is
a limits-to-arbitrage story: the anomaly survives because harvesting it costs more than
it pays.

**Falsification.** The hypothesis fails if any of these hold:

- Gross long/short spread is not reliably positive in either universe.
- Reversal magnitude does not increase as liquidity decreases — no monotone relationship
  between illiquidity and effect size.
- The effect survives realistic costs in the liquid universe at meaningful capacity,
  which would imply free money and a bug in the test.

Check all three explicitly and report each.

---

## The core result

The competition platform almost certainly charges no borrow fee and no realistic spread.
The backtest models both. **The difference between live P&L and cost-adjusted backtest
P&L over the same period is a direct empirical measurement of the limits-to-arbitrage
argument.**

Build the code so this comparison is a first-class output, not an afterthought:

- Run the backtest engine on the live period with costs ON and costs OFF.
- Costs-OFF backtest should track live P&L closely. If it does not, the execution
  assumptions are wrong and need reconciling before any conclusion is drawn.
- Costs-ON vs. costs-OFF is the friction estimate.

Produce a three-line chart: live, backtest costs-off, backtest costs-on.

---

## Deliverables

1. `preregistration.md` — written and committed **before** running the full backtest.
   Predicted direction, expected gross and net Sharpe per universe, expected hit rate,
   chosen benchmark, and explicit falsification criteria. Timestamped, in git.
2. `backtest.py` — the engine.
3. `live_log.csv` — every live trade, logged at entry. Schema below. **This must start
   on day one of the competition; it cannot be reconstructed later.**
4. `results/` — equity curves, summary stats, diagnostic plots.
5. `findings.md` — what happened, and whether it happened for the predicted reasons.

Write the pre-registration first. The author writes it, not the model.

---

## Data

`yfinance` for daily OHLCV. Fall back to `pandas-datareader` or Stooq if unreliable.

- **Period:** 2015-01-01 to present.
- **Fields:** open, high, low, close, adjusted close, volume.
- Cache to `data/` as parquet. Do not re-download every run.

### Intraday subsample

Needed only for the MFE study (below), not the main backtest. yfinance caps 15-minute
history at roughly 60 days, so it will not serve. Use Alpaca's free tier for historical
minute bars.

**Do not build an intraday pipeline for the full universe.** Pull bars for a subsample
of 200–500 spike events, which is sufficient to characterize the path distribution.

### Survivorship bias — read carefully

`yfinance` returns only surviving tickers. Bankrupt and delisted companies are absent.
**This biases this strategy severely and directionally:** the long leg buys large
decliners, and decliners that continued to zero have been deleted. The long side will
look substantially better than reality.

Without a survivorship-free database (check whether the school library has CRSP):

- State the limitation prominently in `findings.md`.
- Bound it by running a current-S&P-500-members version, still biased but where
  bankruptcy is rare enough that the bias is small.
- Never present small-cap long-leg returns as achievable.

---

## Universe construction

Two universes, identical strategy on both. The comparison is the core research result.

**Universe A — Liquid.** S&P 500 constituents, or top 500 US names by market cap.
Filter: price > $5, 20-day median dollar volume > $10M.

**Universe B — Illiquid.** Names ranked 1000–3000 by market cap. Filter: price > $1,
20-day median dollar volume between $100k and $5M.

Both are live-tradeable on the competition platform per current understanding.
**Verify the sub-$5 short restriction directly before relying on Universe B for live
trading** — most platforms block it, and if this one does, Universe B becomes
research-only and the live track runs on Universe A alone.

Assign membership point-in-time where possible. If using a current constituent snapshot,
say so explicitly — it is another survivorship problem.

---

## Signal

For each stock `i` on day `t`:

```
signal[i,t] = -1 * (cumulative return over days t-k to t-1)
```

Default `k = 5`. Test `k` in {1, 2, 3, 5, 10} and report **all** results, not the best.
Normalize cross-sectionally each day (rank or z-score).

### Critical: bid-ask bounce

The single most important technical issue in the project, and the reason naive reversal
backtests produce spectacular fake results.

Daily closes are recorded at whichever side of the spread the last trade hit. A stock
closing at the bid appears to have "fallen," and when it next closes at the ask it
appears to have "reverted" — with no real price movement. In wide-spread names this
artifact alone generates a large apparent effect. It is untradeable, because you buy at
the ask and sell at the bid.

Mandatory:

1. **Skip a day.** Signal from data through `t-1`, enter at the open on `t+1`, not the
   close on `t`. Report results with and without the skip; the gap directly measures the
   bounce contribution.
2. Use `(high + low) / 2` as a bounce-resistant signal price and compare.
3. Expect the skip-day version to be dramatically worse in Universe B. That is the
   honest number.

---

## Portfolio construction

Build **two configurations**. The concentrated one is primary — it is what will actually
be traded — and the decile one is the research comparison.

**Primary — Concentrated (matches live execution).**

- Top 10 and top 20 names per side, both tested.
- Dollar-neutral: equal notional long and short.
- Equal-weight within each leg; also run inverse-volatility weighting.
- Rebalance every `k` days.
- Gross leverage capped at 2.0x.

**Secondary — Decile (research only).**

- Full bottom/top decile long/short, same rules otherwise.

Report both. The concentrated version will have substantially higher variance and a
lower and noisier Sharpe than the decile version — quantifying that difference is itself
a presentable result about the cost of implementation constraints.

**Constraints applying to both:**

- Report realized beta to SPY to confirm neutrality. This is what licenses the claim that
  P&L is attributable to the effect rather than market direction.
- Position cap: no name above 2% of gross exposure in the decile version; in the
  concentrated version position size is set by construction, so cap single-name risk via
  the liquidity rule below.
- Liquidity cap: no position exceeding 1% of the name's 20-day median dollar volume.
  This binds hard in Universe B and is how capacity limits surface. Do not disable it.

---

## Cost model

Costs are the result, not a footnote. Report gross and net separately.

| Component | Universe A | Universe B |
|---|---|---|
| Commission | $0.005/share | $0.005/share |
| Bid-ask (half-spread each way) | 5 bps | 50–150 bps |
| Market impact | square-root model | square-root model |
| Short borrow (annualized, on short notional) | 0.5% | 10–100% |

Impact: `impact_bps = c * sqrt(order_size / ADV) * volatility`, `c ≈ 0.5`. Cite the
calibration used.

**Borrow cost must be endogenous.** Do not use a flat rate in Universe B. Hard-to-borrow
rates on small caps that just spiked are among the highest in the market — precisely the
correlation that destroys this strategy. Model borrow as increasing in recent return and
decreasing in size. Precision is not the point; demonstrating that the cost is correlated
with the signal is.

---

## Path analysis (MFE study)

Purpose: determine empirically **when** reversal resolves, to justify the choice of `k`.
A take-profit rule is a secondary and optional output.

- Compute Maximum Favorable Excursion and Maximum Adverse Excursion for each event over
  the holding window, using the intraday subsample.
- Report the **full distribution** — median and quantiles, not the mean. MFE is heavily
  right-skewed; the mean is pulled by a few enormous reversions and is not a sensible
  basis for a threshold.
- Plot median MFE by day-since-entry. Where it plateaus is the empirically justified `k`.

**If a take-profit rule is tested:**

- Express it as a quantile of the MFE distribution, not a fraction of the mean.
- Fit the distribution on the training period only; apply untouched to test.
- With daily bars you cannot know whether the high or low came first. If stops and
  targets are both tested on daily data, **assume the adverse one filled first.** Any
  other assumption fabricates alpha.
- Report it as a variant against the fixed-horizon baseline, never bundled into it.

Note that stops are structurally hostile to mean reversion: a stop-loss exits precisely
when the signal is strongest. Expect them to reduce performance, and report that
honestly if so.

---

## Validation

**Walk-forward, not a single split.** Fit on 2015–2018, test 2019; roll forward one year;
repeat. Multiple out-of-sample windows show whether the edge is stable or regime-specific.

**Never split randomly.** Stock-day returns are cross-sectionally correlated, so a random
split puts day `t` in train and day `t+1` in test — testing on nearly the same
information. This is the most common way finance backtests quietly cheat.

**Purge and embargo.** With a `k`-day signal and `k`-day hold, observations straddling a
boundary overlap. Purge a `2k`-day window around each split.

**Effective sample size.** 3,000 names × 2,500 days is 7.5M rows but nowhere near 7.5M
independent observations — everything small-cap moves together on a given day. The
effective count is closer to the number of days, and arguably to the number of distinct
market regimes. State this explicitly; do not report standard errors that assume
independence.

---

## Correctness requirements

Each of these silently invalidates results. Verify and note each in `findings.md`.

- **No lookahead.** A signal from day `t` may not trade at day `t` prices. Assert in code.
- **Adjusted vs. raw prices.** Adjusted close for returns; raw close for share counts,
  commissions, and position limits. Mixing these is invisible and common.
- **Corporate actions.** A 1:10 reverse split looks like a 900% return and will dominate
  the top decile. Flag absolute daily moves above 50% and inspect before including.
- **Point-in-time universe.** Do not apply today's market cap ranking to 2015.
- **Delisting returns.** If a stock vanishes mid-hold, do not silently drop it. Assume
  -100% or carry last price forward, and document the choice.

---

## Verification

Run before reporting any result:

1. **Shuffle test.** Permute the signal across stocks within each day, re-run. Net Sharpe
   should collapse to zero. If not, the P&L accounting has a bug.
2. **Sign flip.** Invert the signal. Returns should approximately invert. If both
   directions make money, costs are applied incorrectly.
3. **Single-name trace.** Pick one stock and one rebalance date; hand-verify signal
   value, rank, share count, entry price, exit price, every cost component, and realized
   P&L. Print as a table.
4. **Deflated Sharpe.** You will have tested five values of `k`, two weightings, two
   universes, two configurations. Apply the Bailey / López de Prado deflated Sharpe
   ratio and report it beside the raw figure.

---

## Live tracking

`live_log.csv`, written at entry time, one row per trade:

```
timestamp, ticker, side, shares, entry_price, signal_value, signal_rank,
universe, k_used, intended_exit_date, notes
```

Plus a separate exits log with actual exit timestamp, price, and reason.

Record the **signal value at entry**. Without it, week-15 attribution cannot be
reconstructed, and attribution is the core of the presentation.

Log execution timestamps accurately. Trades happen manually and intraday, not at the
close — the backtest comparison must use matching fill assumptions or the costs-off
reconciliation will fail for reasons unrelated to the hypothesis.

**Benchmark:** for a dollar-neutral strategy the honest hurdle is zero, not SPY. Report
against both, and pre-register which is primary.

**Statistical honesty:** 15 weeks carries a standard error on Sharpe of roughly ±1.5.
The live result is an out-of-sample *observation*, not evidence. State this in the
presentation rather than letting a reader infer it.

---

## Diagnostics to produce

1. Cumulative gross and net equity curves, both universes, both configurations.
2. Live vs. backtest-costs-off vs. backtest-costs-on, over the competition period.
3. Decile spread bar chart — average forward return by signal decile. A monotone
   staircase is evidence of a real effect; a result driven only by extreme deciles is
   more likely noise or microstructure.
4. **Reversal magnitude vs. illiquidity.** Sort by Amihud illiquidity, plot effect size
   per bucket. This is the conditional test of the mechanism. If reversal does not
   strengthen as liquidity worsens, the liquidity-provision story is wrong even if the
   P&L is positive.
5. Skip-day vs. no-skip, quantifying the bounce contribution.
6. Capacity curve: net Sharpe vs. assumed AUM, $100k to $100M.
7. Median MFE by day-since-entry.
8. Concentrated vs. decile Sharpe, showing the cost of implementation constraints.
9. Rolling 60-day Sharpe.
10. Realized beta to SPY over time.

Summary stats: annualized return, volatility, Sharpe, deflated Sharpe, max drawdown, hit
rate, average holding period, turnover, and total cost as a percentage of gross return.

---

## Stack

Python 3.11+, pandas, numpy, matplotlib, yfinance, alpaca-py, pyarrow, scipy, statsmodels.

Vectorize where practical, but favor clarity. This must be explainable line by line in a
presentation.

---

## What a good outcome looks like

A likely and entirely presentable result: the effect is strongly positive gross in both
universes; survives costs weakly or not at all in the liquid universe; looks enormous
gross in the illiquid universe and is destroyed there by spread and borrow; reversal
magnitude increases monotonically with illiquidity; and the live account — trading with
free borrow — outperforms the cost-adjusted backtest by roughly the modeled friction.

That confirms the mechanism, confirms the limits-to-arbitrage explanation for why the
anomaly persists, and explains precisely why a simulator with free borrow once made this
strategy look like genius.

It is a better presentation than a strategy that simply worked.
