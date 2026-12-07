# Pre-Registration: Short-Term Reversal Study

**Author:** Jack Connelly
**Course:** Intermediate Financial Management
**Date committed:** `[ fill in — must be before running the full backtest ]`
**Git commit hash:** `[ fill in after committing — this timestamps the document ]`

---

## Purpose of this document

This document records what I expect to find **before** I look at the results, and what
result would tell me my hypothesis is wrong.

It exists because a backtest can be adjusted until it looks good. Testing five lookback
windows, two weighting schemes, two universes, and two portfolio configurations means at
least forty specifications. Some will look excellent by chance alone. Writing predictions
down in advance is what distinguishes a finding from a selection.

Everything below is committed. Any deviation is recorded in the Deviations Log at the
end, with the date and reason. The log being non-empty is not a failure — an unrecorded
change is.

---

## 1. Hypothesis

**Mechanism.** When a stock makes a large idiosyncratic move over 1–5 days without a
corresponding fundamental change, part of that move reflects liquidity demand rather than
information. Liquidity providers absorb the imbalance and require compensation. As
inventory is worked off, price partially reverts.

**Directional prediction.** Stocks in the top decile of trailing k-day return will
underperform stocks in the bottom decile over the subsequent k days.

**Secondary prediction (the mechanism test).** The magnitude of reversal will increase
monotonically as liquidity decreases. This is the prediction that distinguishes my
mechanism from a curve fit — a spurious result has no reason to be ordered by liquidity.

**Persistence claim.** The effect survives publication because it concentrates in names
where spreads, market impact, and borrow costs exceed the gross return. This is a
limits-to-arbitrage explanation.

---

## 2. Method — committed in advance

These are locked. Changes go in the Deviations Log.

**Sample period:** 2015-01-01 to present. Walk-forward: fit 2015–2018, test 2019; roll
forward one year and repeat.

**Universes:**
- A (Liquid): top 500 US by market cap; price > $5; 20-day median dollar volume > $10M.
- B (Illiquid): market cap rank 1000–3000; price > $1; 20-day median dollar volume
  between $100k and $5M.

**Signal:** `signal[i,t] = -1 × (return from t-k to t-1)`, cross-sectionally normalized.

**Values of k tested:** 1, 2, 3, 5, 10. **All five will be reported**, not the best.

**Entry timing:** signal computed through `t-1`, entry at the open on `t+1` (skip-day).
The no-skip version is reported alongside as a bid-ask bounce diagnostic, not as a
result.

**Portfolio:** dollar-neutral. Primary configuration is concentrated (top 10 and top 20
per side, matching live execution constraints). Decile configuration reported as research
comparison. Gross leverage ≤ 2.0x. No position exceeding 1% of the name's 20-day median
dollar volume.

**Costs modeled:** commission, half-spread each way, square-root market impact, and short
borrow modeled as increasing in recent return and decreasing in market cap.

**Primary metric:** net Sharpe ratio, deflated for multiple testing.

**Benchmark:** Zero. For a dollar-neutral strategy with no intended market exposure, the
honest hurdle is no return at all, not the index. SPY is reported as a secondary
reference only.

---

## 3. Predictions

Fill these in before running anything. Rough is fine — the point is committing to a range,
not being right. A prediction you later miss badly is more informative than one you
hedged into meaninglessness.

### 3.1 Gross performance

| Universe | Config | Predicted gross Sharpe | Predicted hit rate |
|---|---|---|---|
| A (Liquid) | Concentrated | 0.8 | 54% |
| A (Liquid) | Decile | 0.6 | 53% |
| B (Illiquid) | Concentrated | 0.7 | 55% |
| B (Illiquid) | Decile | 0.5 | 52% |

> *What you're committing to: whether you think the raw effect is real, and how much
> the implementation constraint of holding only 10–20 names per side costs you.*

### 3.2 Net performance

| Universe | Config | Predicted net Sharpe |
|---|---|---|
| A (Liquid) | Concentrated | 0.25 |
| B (Illiquid) | Concentrated | -0.80 |

> *This is the real prediction. The gap between your gross and net numbers is your
> stated belief about how much of the anomaly is an accounting illusion.*

### 3.3 Optimal holding period

Predicted best-performing `k`: **1 gross, 5 net.**

Reasoning: Liquidity providers work off inventory within days, so the raw signal should
be strongest at the shortest horizon. But a 1-day holding period implies roughly 250
rebalances a year, and turnover-driven costs scale with that. The gross optimum and the
net optimum should therefore sit at opposite ends of the tested range — and the fact
that they diverge is itself evidence that costs, not signal decay, are the binding
constraint.

### 3.4 Bid-ask bounce contribution

Predicted difference in gross Sharpe, skip-day vs. no-skip:

- Universe A: 0.2 Sharpe
- Universe B: 1.0 Sharpe

> *You've been warned this artifact is large in wide-spread names. Commit to how large.*

### 3.5 The mechanism test

Do you predict reversal magnitude increases monotonically across Amihud illiquidity
buckets? **Yes.**

Predicted ratio of effect size, highest-illiquidity bucket vs. lowest: **3x.**

> *This is the most important prediction in the document. It's the one a curve fit
> cannot produce.*

### 3.6 Live vs. backtest (the core result)

The competition platform charges no borrow fee. Predicted annualized gap between live
P&L and cost-adjusted backtest P&L over the same 15 weeks: **~10 percentage points
annualized**, the bulk of it borrow cost on the short book.

> *If your cost model is right, this gap should approximately equal your modeled
> friction. That correspondence is your thesis, demonstrated with your own two datasets.*

### 3.7 Live result

Predicted 15-week live return: **+3%**

Predicted 15-week live Sharpe: **0.9**

> *Note in advance: the standard error on a 15-week Sharpe is roughly ±1.5. You are
> committing to a number you cannot possibly be evaluated on fairly, and saying so in
> the presentation is the point.*

---

## 4. Falsification criteria

I will treat the hypothesis as **not supported** if any of the following occur:

1. The gross long/short spread is not reliably positive in either universe.
2. Reversal magnitude shows no monotone relationship with illiquidity — the mechanism
   test fails, regardless of whether the strategy is profitable.
3. The shuffle test produces a non-zero net Sharpe, indicating a P&L accounting bug
   rather than a real result.
4. Deflated Sharpe falls below 0.5 in all specifications.
5. The effect survives realistic costs in the liquid universe at institutional capacity,
   which would imply free money and a defect in the test.

Additional criterion I am committing to: if the costs-off backtest fails to track live
P&L within a reasonable tolerance over the competition period, the execution assumptions
are wrong and no conclusion about the cost gap will be drawn until that is reconciled.

---

## 5. What I will not do

Anti-overfitting commitments, made in advance:

- I will not add parameters, filters, or exclusions after seeing results in order to
  improve performance.
- I will not report a subset of the `k` values tested. All five appear in the writeup.
- I will not swap the primary metric after seeing which one looks better.
- I will not extend or truncate the sample period to avoid an unfavorable stretch.
- I will not present the illiquid-universe long leg as achievable, given known
  survivorship bias in the data source.
- If I test anything not listed in Section 2, it is recorded in the Deviations Log and
  counted in the deflated Sharpe adjustment.

**Total specifications I expect to test:** 40. Five `k` values × two weighting schemes ×
two universes × two portfolio configurations. This count feeds the deflated Sharpe
adjustment.

---

## 6. Known limitations, acknowledged in advance

- **Survivorship bias.** yfinance returns only surviving tickers. The long leg buys
  large decliners, and decliners that went to zero are absent from the sample. The long
  side will look better than reality. Not fully fixable without CRSP.
- **Point-in-time universe membership.** Current market-cap snapshots may be applied to
  historical dates, introducing a second survivorship effect.
- **Effective sample size.** ~7.5M stock-day rows, but returns are cross-sectionally
  correlated. Effective independent observations are closer to the number of days, and
  arguably the number of distinct market regimes. Standard errors assuming independence
  would be wrong.
- **Live sample length.** 15 weeks cannot establish statistical significance. The live
  result is an out-of-sample observation, not evidence.
- **Sub-$5 shorting.** Believed permitted but **not yet verified** with the competition
  platform. If it turns out to be blocked, Universe B becomes research-only and the live
  track runs on Universe A alone. To be confirmed before trading begins.

---

## 7. Deviations log

Every change made after this document was committed. Date, what changed, why, and whether
it was made before or after seeing results — the last column is the one that matters.

| Date | Change | Reason | Before or after seeing results? |
|---|---|---|---|
| 2026-08-26 | **Universe A membership is point-in-time S&P 500**, not "top 500 US by market cap" as §2 states. | Point-in-time S&P constituents are reconstructible from a public historical-components file; a point-in-time top-500-by-cap ranking is not, without a share-count history the free data does not provide. The S&P set is the stricter and more defensible choice. | Before. See the note below — this one predates the document. |
| 2026-08-27 | **Three portfolio configurations** (top 10, top 20, decile) rather than the two §5 assumed, giving **80 specifications rather than the predicted 40**. | The README requires both top 10 and top 20 to be tested, plus the decile book as the research comparison. §5 commits to counting whatever is tested in the deflated Sharpe adjustment, and 80 is the count used, so the multiple-testing correction is stricter than pre-registered, not looser. | Before |
| 2026-08-27 | **Runs halt when equity falls below 1% of starting capital** ("ruin"), and the halt date is recorded per row. | Below that threshold target positions round to zero shares and the simulated book is odd lots whose returns are rounding noise. Not a performance filter: 49 of the 80 runs halt, and the halt dates are reported rather than hidden. | Before |
| 2026-08-27 | **Universe A's market-cap input is a dollar-volume proxy** (`cap_source: dollar_volume_proxy`), used only for the size term in the borrow model. Universe B uses full share counts. | The share-count download is the slow path, and for Universe A it feeds only the borrow model's size input — membership is point-in-time S&P 500 regardless. Recorded in `results/manifest.json`. | Before |
| 2026-08-27 | **The MFE path study ran on daily high/low bars, not Alpaca intraday bars.** Every output is labelled `daily_bars`. | The Alpaca credentials in the environment are rejected (HTTP 401 from both the market-data and account endpoints). With daily bars the intra-day ordering of the high and the low is unknown; the plateau-day conclusion does not depend on that ordering, but no stop-or-target rule was evaluated on this data. | During |
| 2026-08-28 | **No take-profit variant was tested**, though the machinery for one exists. | A take-profit rule is an optional secondary output in the README. Net deflated Sharpe is already 0.000 in all 80 specifications; adding trials to that sweep has no upside and would further inflate the multiple-testing count. | After |
| 2026-08-28 | **The Universe B bid-ask-bounce re-test was deliberately NOT run.** | The bounce contribution in Universe B came in near zero against a predicted 1.0 Sharpe, and the leading explanation is that the $100k dollar-volume floor already removed the affected names. Lowering that floor to check would be a new specification chosen after seeing an unexpected result, which §5 of this document forbids. Logged as further work in `findings.md` §3.4 instead. | After |
| 2026-08-28 | **`forced_exits_delisting`, `delist_policy`, `halted_early` and `halt_reason` are now written to every row of `summary.csv`.** | The README requires the delisting count to be disclosed, and the engine computed it but kept it in memory only. Reporting change; no effect on any result. It immediately showed the delisting count is zero in all 80 runs — see `findings.md` §13. | After |
| 2026-08-28 | **The full study was re-run and `results/` regenerated.** | A wiring check (`--quick --max-tickers`) writes the same filenames as the real study and overwrote part of the 2026-08-27 output. The study was re-run as a single process with `--end 2026-08-26` to reproduce the original exactly, and it did: all 80 configurations, every diagnostic CSV and both verification suites are bit-identical to the 2026-08-27 run. No number changed. `backtest.py` now refuses to run a truncated job against a populated `results/`. | After (provenance only; no result changed) |

**Note on the first entry.** The point-in-time S&P 500 choice was implemented in
`strev/universe.py` on 2026-08-26 at 17:35, before this document was written at 20:16.
It is therefore not a deviation made after committing — it is a case of the document's §2
not being updated to match the code as already built. Recorded here on 2026-08-28 for
completeness rather than because it was a later change.

**Note on the engine check.** `results/_engine_check/` came from a deliberately truncated
run made at 2026-08-26 18:01, which is also before this document existed. It is a
pipeline check on two years, one `k` and one portfolio configuration — nothing in it is a
finding, and no number from it appears in the writeup. The full study did not start until
2026-08-27 01:07, after this document was written.

---

## Sign-off

I commit to the predictions and constraints above prior to examining any backtest output.

**Signed:** `[ ]`
**Date:** `[ ]`
