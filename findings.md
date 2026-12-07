# Findings — Short-Term Reversal

What happened, and whether it happened for the predicted reasons.

**Backtest run:** `backtest.py run --universe both --n-shuffles 20 --mfe-events 300`,
2015-01-01 to 2026-08-26, 80 configurations, both universes.
**Sources:** `results/summary.md`, `results/summary.csv`, `results/manifest.json`,
`results/universe_*/`. Every number below is traceable to one of those files.
**Predictions being scored:** `preregistration.md`, written before the run.

The generated files state what happened. This document states what it means, and it is
written to be checkable against them rather than believed.

---

## 0. Status of the two tracks

**Track 1 — Backtest. Complete.** All 80 configurations ran; the verification suite
passes in both universes; the walk-forward, capacity, decile, illiquidity, bounce and
path diagnostics are all produced.

**Track 2 — Live. Tooling complete, zero trades.** `live_log.csv` and `live_exits.csv`
exist and are empty apart from their headers. Order generation, fill logging and the
position/exit view are now built (`backtest.py live-signal`, `live-log-fills`,
`live-status`; see section 9), so the track is executable — but nothing has been traded,
and until fills exist there is no live result.

This matters more than it looks. The README names the live-versus-backtest comparison as
*the core result* of the project, and it is the one result that does not yet exist.
Section 9 is therefore a procedure, not a finding. Everything else here is final.

---

## 1. Headline

**The reversal effect is present and statistically visible gross. It is destroyed by
costs in both universes, by a margin that is not close. And the mechanism test — the one
prediction a curve fit could not have produced — fails.**

| | Universe A (liquid) | Universe B (illiquid) |
|---|---|---|
| Decile long/short spread, per 5-day period | **+10.5 bps** (t = 1.8) | **+66.2 bps** (t = 5.4) |
| Primary config gross Sharpe | +0.29 | +0.33 |
| Primary config **net** Sharpe | **−0.69** | **−2.86** |
| Cost drag, annualised | **22.3 pp** | **65.7 pp** |
| Reversal vs. illiquidity, Spearman ρ | +0.10 | +0.10 |
| Monotone in illiquidity? | **No** | **No** |

Primary configuration throughout: `k = 5`, top 20 per side, equal weight, close-price
signal, skip-day entry, costs ON — `U*_k5_top20_equal_close_skip_costsON`.

Two-thirds of the predicted story survives. The gross effect is real, larger in the
illiquid universe, and dies on contact with realistic costs. The part that does not
survive is the conditional test: reversal is *not* ordered by illiquidity. Section 5 is
the most important section in this document and it is the one that goes against us.

---

## 2. Falsification criteria, answered

The README sets three. The pre-registration sets five. Both are answered in the form they
were written, with no reinterpretation after the fact.

### README criterion 1 — "Gross long/short spread is not reliably positive in either universe."

**Not triggered.** Universe A: +10.5 bps per 5-day period, t = 1.8 across 2,923 days.
Universe B: +66.2 bps, t = 5.4 across 2,686 days. Universe B is unambiguous; Universe A
is positive but marginal — t = 1.8 is not a number to lean on, and the honest reading of
Universe A gross is "probably real, small, and not cleanly separable from noise on this
sample."

Neither decile staircase is monotone (`results/universe_*/03_decile_spread.csv`). In
Universe A the ordering is clean from decile 1 to decile 9 and decile 0 sits out of place;
in Universe B the top decile carries a disproportionate share — 1.11% mean forward return
against 0.37–0.57% for every other decile. Per the README, a result driven mainly by the
extreme decile is more likely microstructure than a broad effect. Universe B's spread is
substantially an extreme-decile phenomenon and should be presented that way.

### README criterion 2 — "Reversal magnitude does not increase as liquidity decreases."

**TRIGGERED.** See section 5.

### README criterion 3 — "The effect survives realistic costs in the liquid universe at meaningful capacity."

**Not triggered — comprehensively.** Net Sharpe is negative in **79 of 80** configurations.
The single exception is `UA_k5_top20_equal_close_skip_costsOFF`, which is the costs-OFF
twin and by construction has no costs to survive. There is no free money here, and its
absence is a point in favour of the cost model rather than against the strategy.

### Pre-registration criterion 3 — "The shuffle test produces a non-zero net Sharpe."

**Not triggered.** 20 seeds, Universe A: mean shuffled gross Sharpe −0.06, 0.9 standard
errors from zero. Universe B likewise passes. The P&L is attributable to the signal, not
to the accounting.

### Pre-registration criterion 4 — "Deflated Sharpe falls below 0.5 in all specifications."

**Not triggered on gross; triggered emphatically on net.** Six of 80 configurations clear
a deflated Sharpe probability of 0.5 on gross returns, the highest being
`UB_k1_top20_invvol_close_skip_costsON` at 0.875. On **net** returns the deflated Sharpe
probability is 0.000 in **all 80**, the maximum across the entire sweep being 1.3 × 10⁻²⁴.

The hurdle is worth stating explicitly, because it is the cleanest way to show what the
search cost. With 80 trials, the expected maximum Sharpe under the null — a strategy with
no edge at all — is **0.58 in Universe A and 1.22 in Universe B** (`sr0_annualised_gross`).
Universe A's best gross Sharpe anywhere in the sweep is 0.63. That is a coin-flip against
the multiple-testing hurdle. Universe B's best is 1.80, which does clear its hurdle, but
that configuration (`k = 1`) is ruined by costs inside three years.

**Verdict on the hypothesis as pre-registered: not supported.** Criterion 2 fires on its
own, and criterion 2 was designated in advance as the one that matters most.

---

## 3. Predictions versus outcome

Scored against `preregistration.md` §3. Nothing here was adjusted after seeing results.

### 3.1 Gross performance

| Universe | Config | Predicted Sharpe | Actual | Predicted hit rate | Actual |
|---|---|---:|---:|---:|---:|
| A | Concentrated (top 10) | 0.80 | **+0.45** | 54% | **50.1%** |
| A | Concentrated (top 20) | 0.80 | **+0.29** | 54% | **50.1%** |
| A | Decile | 0.60 | **+0.40** | 53% | **50.3%** |
| B | Concentrated (top 10) | 0.70 | **+0.64** | 55% | **50.9%** |
| B | Concentrated (top 20) | 0.70 | **+0.33** | 55% | **51.1%** |
| B | Decile | 0.50 | **+0.30** | 52% | **51.2%** |

Gross Sharpe was over-predicted by roughly a factor of two everywhere. Hit rate was
over-predicted badly and consistently: every configuration lands within 1.2 points of a
coin flip. The edge, such as it is, comes from the size of winners relative to losers and
not from being right more often — which is the correct shape for a liquidity-provision
story, but it means the strategy is far more dependent on the tail than the predictions
assumed.

Universe B's concentrated Sharpes carry a caveat that section 7 develops: those costs-ON
runs are ruined before the sample ends, so the figures cover a truncated window.

### 3.2 Net performance

| Universe | Config | Predicted net Sharpe | Actual |
|---|---|---:|---:|
| A | Concentrated (top 20) | +0.25 | **−0.69** |
| B | Concentrated (top 20) | −0.80 | **−2.86** |

Both missed, in the same direction, by a lot. The Universe A prediction of a positive net
Sharpe was the substantive belief in the pre-registration — that the liquid universe would
be marginally harvestable — and it is wrong. Universe B was predicted to fail, and it
fails about 3.5× harder than predicted.

The direction of the miss is worth being explicit about: **the pre-registration
under-estimated costs, not the effect.** Gross came in at roughly half of prediction; net
came in at roughly minus four times it.

### 3.3 Optimal holding period

Predicted: `k = 1` gross, `k = 5` net, on the reasoning that inventory is worked off
quickly but turnover costs scale with rebalance frequency.

| | Best gross `k` | Best net `k` |
|---|---|---|
| Universe A | **2** (top20 equal, +0.60) | **5** (top10 invvol, −0.45) |
| Universe B | **1** (top20 invvol, +1.80) | **10** (top10 equal, −1.09) |

Half right. The gross optimum sits at the short end in Universe B exactly as predicted,
and one step further out in Universe A. The net optimum sits at the long end in both, and
further out than predicted in Universe B.

The *shape* of the prediction — that the gross and net optima sit at opposite ends of the
tested range, because costs rather than signal decay are the binding constraint — is
confirmed cleanly. Annual turnover runs at 557× gross book at `k = 1` and 54× at `k = 10`
in Universe A, and the cost drag falls from 68 pp/yr to 11 pp/yr across that range while
gross return moves the other way. That divergence is the finding; the exact argmin is not.

### 3.4 Bid-ask bounce contribution

Gross Sharpe lost by skipping a day — entering at the open of `t+1` rather than the close
of `t`:

| | Predicted | top 10 | top 20 | decile |
|---|---:|---:|---:|---:|
| Universe A | 0.20 | **+0.17** | **+0.17** | **+0.12** |
| Universe B | 1.00 | **+0.21** | **−0.06** | **−0.02** |

Universe A is predicted almost exactly. **Universe B is the surprise of the study.** The
bounce contribution in the illiquid universe was predicted at 1.0 Sharpe and comes in at
essentially zero — slightly *negative* for the top-20 and decile books, meaning the
skip-day version is marginally better rather than dramatically worse.

This contradicts the strongest prior in the whole document. The `hl2` cross-check, which
substitutes `(high + low) / 2` for the close as the signal price and is far less sensitive
to which side of the spread the last print landed on, does not settle it either way:

| gross Sharpe, skip-day | close | hl2 |
|---|---:|---:|
| A top 10 | +0.45 | +0.23 |
| A top 20 | +0.29 | +0.19 |
| A decile | +0.40 | +0.25 |
| B top 10 | +0.64 | +0.15 |
| B top 20 | +0.33 | +0.33 |
| B decile | +0.30 | +0.42 |

In Universe A `hl2` lowers gross Sharpe consistently. In Universe B it is mixed — sharply
down for top 10, flat for top 20, up for the decile. If closing-print bounce were
inflating Universe B's close-price results, `hl2` should have deflated them uniformly.
It does not.

The leading explanation is that **the liquidity filter already removed the affected
names.** Universe B requires 20-day median dollar volume above $100k and a price above
$1, and the funnel in `manifest.json` shows the dollar-volume band cutting the daily
universe from 823 names to 545 — the single largest filter in the study. The names where
bounce is largest are plausibly on the wrong side of that cut.

That explanation is testable: re-run Universe B with the dollar-volume floor lowered and
see whether the bounce contribution reappears. **It is not run here**, because it would be
a post-hoc specification added after seeing an unexpected result, which §5 of the
pre-registration forbids. It belongs in further work. The honest presentation line is that
the bounce was predicted to be large in Universe B and measured to be absent, with the
filter as the leading suspect and the test deliberately deferred.

### 3.5 The mechanism test

Predicted: monotone increase across Amihud illiquidity buckets; effect-size ratio
highest-bucket to lowest of 3×.

**Monotone: no, in both universes.** Spearman ρ = +0.10 in each. Section 5.

### 3.6 and 3.7 — Live

Not yet measurable. Section 9.

---

## 4. Where the money goes

The cost model is the result, so the decomposition is reported rather than the total.
Primary configuration, whole run, on $1,000,000 of starting capital:

| Component | Universe A | share | Universe B | share |
|---|---:|---:|---:|---:|
| Commission | $98,376 | 9% | $78,703 | 7% |
| **Half-spread** | **$840,071** | **77%** | **$651,760** | **61%** |
| Market impact | $117,526 | 11% | $187,006 | 18% |
| Short borrow | $34,663 | 3% | $144,667 | 14% |
| **Total cost** | **$1,090,637** | | **$1,062,135** | |
| Gross P&L | $191,817 | | $71,765 | |
| Mean borrow rate on shorts | 0.93% | | **38.7%** | |

**Spread is the killer, not borrow.** This is the most presentation-relevant finding after
the mechanism test, and it is a genuine correction to the project's own framing. The
README and the pre-registration both anticipate borrow cost as the mechanism that destroys
the illiquid strategy. It is not. In Universe B the half-spread costs 4.5× what borrow
costs; in Universe A, 24×.

The reason is turnover. A `k = 5` book turns over roughly 100× its gross value per year and
pays the half-spread twice on every turn. Borrow accrues at 38.7% annualised on the
Universe B short leg — an enormous rate, and the endogenous model is working exactly as
specified — but it accrues over a five-day hold, so it costs about 0.77% per position
while the round trip across a 50–150 bp half-spread costs 1.0–3.0%.

**This does not weaken the limits-to-arbitrage argument; it relocates it.** The claim
"this anomaly survives because harvesting it is too expensive" is confirmed. The claim
"and the expense is chiefly the cost of borrowing hard-to-borrow small caps" is not. The
expense is chiefly the cost of crossing the spread, two hundred times a year, in names
whose spreads are wide for the same reason their reversal is large.

That also changes what the live comparison will measure, and section 9 accounts for it.

### The endogenous borrow model does what it was built to do

Mean short-leg borrow rate: 0.93% in Universe A, 38.7% in Universe B — a 42× ratio
produced by a model that keys off recent return and size, not by a flat per-universe
constant. The single-name trace shows it at position level: 0.70% annualised on a Universe
A short, 15.63% on a Universe B short. The correlation between the signal and the cost of
shorting is demonstrated, which was the stated point of modelling it endogenously.

### Leverage never reaches its cap in Universe B

Mean gross leverage: 1.79× in Universe A against a 2.0× cap; **0.65× in Universe B**. The
1%-of-median-dollar-volume liquidity cap binds hard and continuously in the illiquid
universe, and mean capacity utilisation there is 0.33 against 0.99 in Universe A. The book
cannot deploy the capital it has. That is not a defect in the run — it is the capacity
limit surfacing exactly where the README said it would, and it belongs in the presentation
as a finding rather than buried as a parameter.

---

## 5. The mechanism test — the prediction that fails

This is the conditional test of the liquidity-provision story, and the pre-registration
named it "the most important prediction in the document … the one a curve fit cannot
produce." It fails.

Average long/short spread by Amihud illiquidity quintile, in basis points per 5-day period
(`results/universe_*/04_reversal_vs_illiquidity.csv`):

| Quintile | Universe A | t | Universe B | t |
|---|---:|---:|---:|---:|
| 0–20% (most liquid) | 4.8 | 1.0 | 29.1 | 3.3 |
| 20–40% | **21.1** | 4.2 | 41.7 | 3.9 |
| 40–60% | 9.0 | 1.8 | 26.1 | 2.8 |
| 60–80% | 5.3 | 1.1 | 24.0 | 2.3 |
| 80–100% (least liquid) | 7.4 | 1.5 | **73.2** | 3.8 |

Spearman ρ = +0.10 in both. Monotone: no, in both.

**What the evidence does and does not support.**

*Against the mechanism:* there is no ordering. In Universe A the largest effect sits in the
*second-most-liquid* quintile and the least liquid quintile is unremarkable. A
liquidity-provision story predicts a staircase, and there is no staircase in either
universe. Taken at face value, criterion 2 fires and the mechanism is not supported.

*Partly for the mechanism, stated as the weaker claim it is:* the between-universe
comparison is strongly ordered. Universe B's spread is 6.3× Universe A's — 66.2 against
10.5 bps — and Universe B's least-liquid quintile alone is 73.2 bps, 2.5× its own
most-liquid quintile against a predicted 3×. Mean Amihud illiquidity in Universe B's top
quintile is 0.248 against 0.000213 in Universe A's, three orders of magnitude apart. So
effect size *does* rise with illiquidity across the range spanning the two universes; it
does not rise smoothly *within* either one.

The most defensible reading is that the within-universe Amihud sort is too weak an
instrument to order the effect, while the between-universe difference — a sort on the same
construct at far greater separation — does order it. That reading is sympathetic to the
hypothesis, and the pre-registration explicitly committed to the within-universe
monotonicity test as the deciding one. **The pre-registered criterion fires and should be
reported as firing.** Arguing that the between-universe result is the better test is a
post-hoc rescue; it belongs in "how to run this study next time," not in a defence of why
the criterion does not count.

The pre-registration's anti-overfitting section anticipated exactly this temptation. The
presentation is stronger for taking the hit.

---

## 6. Capacity

Net Sharpe against assumed AUM (`results/universe_*/06_capacity_curve.csv`), primary
configuration:

| AUM | A: net Sharpe | A: utilisation | B: net Sharpe | B: utilisation |
|---|---:|---:|---:|---:|
| $100k | −0.67 | 89% | −4.77 | 71% |
| $300k | −0.69 | 96% | −4.07 | 55% |
| $1M | −0.69 | 99% | −2.86 | 33% |
| $3M | −0.74 | 100% | −2.90 | 18% |
| $10M | −0.83 | 100% | −4.12 | 2% |
| $30M | −0.94 | 97% | −4.35 | 1% |
| $100M | −0.93 | 73% | −4.35 | 0.2% |

Universe A degrades gently and monotonically, from −0.67 at $100k to −0.94 at $30M, as
impact costs scale with order size. It is negative at every point, so there is no
"capacity below which it works" — the curve measures how much worse it gets, not where it
stops working.

Universe B degrades differently and more informatively. Capacity utilisation collapses
from 71% to effectively nothing as AUM rises, because the 1%-of-ADV liquidity cap refuses
to deploy the capital. By $10M the book is barely trading; at $100M it deploys 0.2% of the
money. **The illiquid strategy does not fail at scale by losing more; it fails by becoming
impossible to implement at all.** That distinction is the capacity result worth presenting.

Universe B's non-monotone Sharpe across the AUM range (−4.77, −4.07, −2.86, −2.90, −4.12)
is a consequence of the ruin halt interacting with position sizing and should not be
over-read. The utilisation column is the reliable signal in that panel.

---

## 7. Ruin, and why several rows cover different windows

A run halts when equity falls below 1% of starting capital, because past that point target
positions round to zero shares and the simulated book is odd lots whose returns are
rounding noise.

**49 of the 80 configurations are ruined before the sample ends** — 10 of 40 in Universe
A, and **39 of 40 in Universe B.** Every Universe A `k = 1` configuration is ruined in
2018–2019. The Universe B primary is ruined on 2021-01-06. The `end` column in
`results/summary.csv` and `results/12_k_sweep_universe*.csv` carries the halt date for
every row, and `halted_early`, `halt_reason` and `forced_exits_delisting` are carried
there too (see section 12).

The Universe B number is the one to say out loud. Only one of forty illiquid
configurations survives eleven years with costs switched on, and it survives by trading so
little that the liquidity cap has stopped it deploying capital. This is not a strategy
that underperforms; it is a strategy that goes to zero.

Two consequences that must not be glossed:

**Do not difference the costs-ON and costs-OFF final numbers.** In Universe B the costs-ON
primary spans 2015-12-11 to 2021-01-06 while its costs-OFF twin spans 2015-12-11 to
2026-08-26. Their end-to-end figures are not measured over the same window. That the
friction alone is what ends the account is the finding; the arithmetic difference of two
numbers over different spans is not a friction estimate. The live reconciliation is
unaffected — it aligns all three series on common dates and reports `n_overlapping_days`.

**Universe B's concentrated gross edge is weaker than the headline suggests.** The +0.33
gross Sharpe for the Universe B primary is measured on the truncated 2015–2021 window. The
costs-OFF twin, which survives the full sample, has a gross Sharpe of **−0.11** and an
annualised gross return of **−1.6%**. The two are not the same book — the costs-OFF run
has more equity, so the liquidity cap binds harder and mean leverage is 0.27× against
0.65× — but the honest statement is that **the concentrated top-20 implementation in
Universe B has no demonstrable gross edge over the full sample.** What survives in Universe
B is the *cross-sectional decile spread* (+66.2 bps, t = 5.4), which is a statement about
the signal, not about a tradeable twenty-name book.

---

## 8. Path analysis (MFE / MAE)

`results/universe_*/07_mfe_summary.csv`, 300 sampled positions per universe, 10-day
horizon.

Median MFE plateaus at **day 5 in Universe A** and **day 4 in Universe B**. That is direct
empirical support for `k = 5` as the holding period, arrived at from the path distribution
rather than from whichever `k` backtested best — which is the entire reason the study is
specified this way.

The distribution is right-skewed exactly as warned: mean MFE runs 1.4–1.7× the median at
every horizon (`mfe_skew_ratio_mean_over_median`), so a take-profit threshold expressed as
a fraction of the mean would sit far out in a tail that most positions never reach.
Quantiles are reported throughout; the mean appears once per row, labelled
`mfe_mean_for_contrast`, for no purpose other than showing the skew.

At day 5, Universe A: median MFE +3.20%, median MAE −2.64%, median close-to-close return
+0.04%. Universe B: median MFE +6.64%, median MAE −6.35%, median close-to-close return
+0.65%. The excursions are large and roughly symmetric while the realised close-to-close
return is near zero — the path wanders far in both directions and ends up nowhere, which is
why a fixed-horizon exit captures so little of the MFE, and why stops would capture less
still. Stops are structurally hostile to mean reversion: a stop-loss exits precisely when
the signal is strongest.

No take-profit variant is reported. The machinery exists — `strev/mfe.py`
`fit_take_profit` / `evaluate_take_profit`, fitting the threshold as an MFE quantile on
train only and assuming the adverse level filled first when both were touched on a day —
but a take-profit rule is an optional secondary output in the README, and adding trials to
a sweep whose net deflated Sharpe is already zero everywhere has no upside.

### Caveat: this ran on daily bars, not intraday

**`source: daily_bars`** in `manifest.json` for both universes. The README specifies
Alpaca free-tier minute bars for a 200–500 event subsample. `APCA_API_KEY_ID` and
`APCA_API_SECRET_KEY` are set in the environment, but the credentials are **rejected**:
`https://data.alpaca.markets/v2/stocks/bars` returns HTTP 401 for both the `iex` and `sip`
feeds, and `https://paper-api.alpaca.markets/v2/account` returns
`{"message": "unauthorized."}` for the same pair. `strev/mfe.py` fell back to daily
high/low bars and labelled every output accordingly, which is the designed behaviour.

**What this costs:** with daily bars it is unknowable whether the high or the low came
first within a day. MFE and MAE as reported are correct as *bounds over the day* and
silent about ordering. The plateau-day conclusion is robust to this — it depends on where
median MFE stops growing, not on intraday sequencing — but any stop-and-target rule
evaluated on this data would be unreliable, and none is reported.

Once working credentials are available, `python backtest.py mfe --universe A` re-runs the
path study alone and relabels the output `intraday_15min`. Nothing else in the study
depends on it.

---

## 9. The core result: live versus backtest — procedure, not yet a finding

The README names this the central output: run the engine on the live period with costs ON
and costs OFF, and the difference between live P&L and the cost-adjusted backtest is a
direct empirical measurement of the limits-to-arbitrage argument.

**It cannot be produced yet.** `live_log.csv` contains a header and no trades.

The machinery is built and waiting: `python backtest.py live-reconcile --universe A
--capital 100000 --weeks 15` produces `results/02_live_vs_backtest.png` — the three-line
chart of live, backtest costs-off and backtest costs-on — aligned on common dates.

**Order generation now exists** (`strev/livesignal.py`, `backtest.py live-signal`), which
removes the one thing that made day one impractical: the basket had to be hand-computed,
and `log_entry` refuses a row without the `signal_value` that only the signal code knows.
The ticket is built by calling `signals.build_signal` and `portfolio.build_targets`
directly — the engine's own functions, not a second implementation of the rules — because
a live book selected by parallel code would make this comparison measure the difference
between two programs rather than between two cost regimes. Two properties of the generated
ticket matter to the comparison and are recorded on every one: shares are sized at the
last close rather than the next open the order fills at (the engine sizes at the fill
price; live, that price does not exist yet), and a ticket whose open has already passed is
marked stale and refuses to write, because entering a day late fills at a price the
backtest never sees and silently widens the very gap this section measures.

What is still outstanding is the part no code can supply: **actual fills.** Zero trades
have been placed, so this section remains a procedure.

Three things to get right when the competition starts, in order of how badly they break
the comparison if missed:

1. **Log the signal value at entry, at the moment of the fill.** Neither the signal value
   nor the true intraday execution timestamp can be reconstructed later, and week-15
   attribution is impossible without both. `strev.live.log_entry` takes them.
2. **The costs-OFF backtest must track live P&L closely before any conclusion is drawn.**
   If it does not, the execution assumptions are wrong, and the pre-registration commits
   in advance to reconciling that before interpreting the cost gap. Trades happen manually
   and intraday, not at the close; the fill assumptions must match, or the reconciliation
   fails for reasons that have nothing to do with the hypothesis.
3. **Note what the predicted gap is now known to get wrong.** The pre-registration predicts
   a ~10 pp annualised gap, "the bulk of it borrow cost on the short book." Section 4 shows
   borrow is 3% of cost in Universe A and 14% in Universe B, while the half-spread is
   61–77%. What the live account actually reveals will depend mostly on what the platform
   charges for *spread* — it fills at a mid or last price, most likely, which is exactly
   where the friction hides. **The predicted magnitude stands as pre-registered and will be
   scored as written.** This paragraph records, before any live data exists, that the
   predicted *composition* is already known to be wrong.

**Also outstanding before trading:** the pre-registration flags that sub-$5 shorting is
believed permitted but unverified with the competition platform. Universe B's filter allows
names down to $1. If the platform blocks it, Universe B becomes research-only and the live
track runs on Universe A alone. This needs a direct answer from the platform, not an
assumption.

**Statistical honesty, to be stated in the presentation rather than left to inference:**
15 weeks carries a standard error on Sharpe of roughly ±1.5. Whatever the live account
does, it is an out-of-sample *observation*, not evidence. The pre-registered benchmark is
zero, not SPY, because the book is dollar-neutral; SPY is reported as a secondary
reference only.

---

## 10. Validation

### Walk-forward

Eight out-of-sample windows in Universe A — train from 2015 rolling forward, test one year
at a time, with a 10-day purge and embargo around each split
(`results/universe_A/walk_forward.csv`):

| Test year | Gross Sharpe | Net Sharpe | Beta |
|---|---:|---:|---:|
| 2019 | −0.24 | −2.00 | 0.37 |
| 2020 | +0.82 | +0.26 | 0.26 |
| 2021 | −0.88 | −1.87 | 0.47 |
| 2022 | +0.84 | −0.01 | 0.23 |
| 2023 | +0.18 | −1.03 | −0.01 |
| 2024 | −0.37 | −1.47 | 0.21 |
| 2025 | +0.14 | −0.64 | 0.63 |
| 2026 (152 days) | +1.50 | +0.96 | −0.10 |

Gross Sharpe alternates sign year to year with no stability whatever. Net Sharpe is
positive in two of eight windows — 2020 and the partial 2026 — and those are the two
highest-volatility, highest-dispersion regimes in the sample. That is consistent with the
liquidity-provision story, since compensation for providing liquidity should be largest
when liquidity is scarcest. It is equally consistent with two lucky years out of eight. Two
observations cannot distinguish them.

**Universe B has only two walk-forward windows** (2019 and 2020), both with net Sharpe
below −3.9, because the account is ruined in early 2021 and there is nothing left to test
forward on.

The correct summary is that the edge is regime-dependent and not stable, and that no window
shows net profitability that would survive the multiple-testing hurdle.

Splits are never random. The README's warning applies precisely here: with a `k`-day signal
and `k`-day hold, a random split puts day `t` in train and day `t+1` in test and tests on
nearly the same information. All splits are chronological with a `2k` purge and embargo.

### Effective sample size

Universe A's panel is 756 names × 3,054 days. That is 2.3M stock-day rows, and it is
**not** 2.3M independent observations — names move together on a given day.
`summary.csv` reports `sample_n_trading_days` (2,921),
`sample_n_independent_holding_periods` (584 at `k = 5`) and `sample_n_calendar_years`
(11.59), and deliberately reports no stock-day count at all.

The number to reason with is **584 non-overlapping five-day periods**, and arguably the
number of distinct market regimes in eleven years, which is a single-digit number. No
standard error assuming independent stock-days appears anywhere in this study, and none
should appear in the presentation.

### Deflated Sharpe

Every raw Sharpe in `summary.csv` is accompanied by `deflated_sharpe_prob_gross` and
`deflated_sharpe_prob_net`, computed against the full 80-trial count (Bailey & López de
Prado 2014), along with `sr0_annualised`, the expected maximum Sharpe under the null given
that many trials. Section 2 gives the numbers. The short version: **on net returns, nothing
in this study clears the multiple-testing hurdle, and it is not close.**

---

## 11. Verification

`results/universe_*/verification.txt`. All tests pass in both universes.

**Accounting identity.** Final equity reconciles to the sum of daily P&L and costs to
within floating-point error, gross and net.

**Dollar neutrality.** Mean absolute long/short imbalance at construction is 0.0005% of
gross, maximum 0.002%, against a 1% tolerance. The book is neutral when it is built.
Intra-period drift — unhedged movement between rebalances — averages 0.03% of gross, and is
what realised beta measures separately.

**Shuffle test.** 20 seeds, signal permuted across names within each day. Universe A: mean
shuffled gross Sharpe −0.06 ± 0.30, which is 0.9 standard errors from zero. The P&L
accounting does not manufacture returns from a scrambled signal.

**Sign flip.** Gross return correlation between the base and flipped books is −0.985;
flipped-over-base mean gross return is −0.97. Returns invert as they should, and the
flipped book does **not** also make money after costs — which is the check that catches
costs applied with the wrong sign.

**Single-name trace.** One position, hand-checkable end to end: ADSK, period 291. Signal
decision date 2020-10-21, raw signal −0.0543, normalised −0.4718, cross-sectional rank 431
of 443 → short. Entry 2020-10-22 at the open, raw price $254.52, 84 shares short,
$21,379.68 notional. Exit 2020-10-29 at $238.33 adjusted. Gross P&L $1,359.96, matching the
engine to the cent. Costs: $0.42 + $0.42 commission, $17.01 + $15.85 half-spread, $1.37 +
$1.59 impact, $2.81 borrow at 0.70% annualised. Net P&L $1,320.47. Every component is
reproducible by hand from the printed table.

---

## 12. Correctness requirements

The README lists five failure modes that silently invalidate results. Each is verified and
stated here.

**No lookahead.** Structural and asserted. The signal is written
`-price.pct_change(k).shift(1)`, so the value on row `t` depends only on rows `t-1` and
`t-1-k`. `signals.assert_no_lookahead` re-checks it numerically anyway on every run
(`strev/study.py`), because "structural" arguments are how backtests cheat. The
single-name trace confirms `signal_precedes_entry` and `entry_before_exit` at position
level, and `notes["no_lookahead_asserted"]` is set on every result.

**Adjusted versus raw prices.** Separated throughout, and visible in the trace, which
prints both: adjusted prices for returns and P&L, raw prices for share counts, commissions
and position limits. Where a corporate action separates the two, the share count still
comes from the raw price and the P&L still comes from the adjusted one.

**Corporate actions.** Absolute daily moves above 50% are flagged — 479 in Universe A,
6,160 in Universe B (`manifest.json` → `panel.suspect_moves`). Flagged name-days are
excluded from the signal via a rolling mask over the lookback window
(`raw_signal(..., exclude_suspect=True)`) rather than allowed into the extreme decile,
which is where a mis-adjusted reverse split would otherwise sit every single day.

**Point-in-time universe.** `membership_is_pit: true` in both universes. Universe A uses
reconstructed point-in-time S&P 500 membership from a cached historical-components file,
not a current snapshot. Universe B ranks by market cap at each rebalance using cached
share counts (`cap_source: shares_full`). Today's ranking is not applied to 2015.

*One documented deviation:* Universe A's `cap_source` is `dollar_volume_proxy`, used only
for the size term in the borrow model. Membership itself is point-in-time S&P 500.
Recorded in `manifest.json`.

**Delisting returns.** Policy is `carry_forward`: a name whose data ends mid-hold is
force-exited at its last available price rather than silently dropped. This is the
*optimistic* of the two choices the README offers — assuming −100% is the pessimistic one.
The per-run count was previously emitted only to the engine's in-memory notes and not
persisted; `forced_exits_delisting`, `delist_policy`, `halted_early` and `halt_reason` are
now written to every row of `summary.csv` (`strev/metrics.py`), which is where the README's
disclosure points.

**Persisting that count turned out to measure something else entirely.**
`forced_exits_delisting` is **0 in all 80 configurations** — across eleven years, 756
liquid names and 2,913 illiquid ones, not one position was ever force-exited because its
name stopped trading. In real markets that is impossible: names ranked 1,000–3,000 by
market cap delist constantly, through bankruptcy, acquisition and exchange rules. A zero
here is not a clean bill of health for the delisting logic. It is the survivorship bias in
section 13, measured directly rather than merely acknowledged — the policy never fires
because the data contains no delistings to fire on.

---

## 13. Limitations

### Survivorship bias — stated first because it is the largest

**`yfinance` returns only surviving tickers. Bankrupt and delisted companies are absent
from this data entirely.**

This biases this particular strategy severely and *directionally*. The long leg buys large
decliners. Decliners that continued to zero have been deleted from the sample. The long
side of every result in this study therefore looks better than it would have been in
reality, and there is no way to quantify how much better from within this data.

**There is a hard number for this, and it should go in the presentation.** The engine
records every position force-exited because its name stopped trading mid-hold. Across all
80 configurations, eleven years, 756 liquid names and 2,913 illiquid ones, that count is
**zero**
(`forced_exits_delisting` in `summary.csv`). Not one delisting. Anyone who has looked at
the small-cap tape knows what the real number is, and it is not zero — which is precisely
the point. The survivorship filter runs upstream of the backtest, in what `yfinance` will
hand over at all, so the strategy is never once asked to hold a company on its way out of
existence. A single statistic makes the limitation concrete instead of hypothetical.

Universe A is the bound the README asks for: it uses point-in-time S&P 500 membership,
where outright bankruptcy is rare enough that the bias is small. That is the number to
present.

**Universe B's long-leg returns are not achievable and must never be presented as though
they were.** Names ranked 1,000–3,000 by market cap at prices down to $1 are precisely the
population where the missing companies are, and Universe B is where the headline gross
spread (+66 bps, t = 5.4) comes from. The carry-forward delisting policy compounds it:
within the sample, a name that stops trading exits at its last price rather than at zero.

The correct fix is a survivorship-free database. Checking whether the school library has
CRSP access is the highest-value remaining action on this project, and it is worth doing
before the presentation rather than after.

### Realised beta is not zero

+0.25 in Universe A and +0.22 in Universe B on the primary configuration, and it drifts —
the walk-forward table shows it ranging from −0.10 to +0.63 by year.

This is **not** a sizing error. The verification suite shows the book is dollar-neutral at
construction to within 0.05% of gross. It is a structural property of the strategy: the
long leg buys names that just fell and the short leg sells names that just rose, and recent
losers carry more beta than recent winners. **A dollar-neutral reversal book is not a
beta-neutral book.**

This weakens, without destroying, the claim that the P&L is attributable to the effect
rather than to market direction. Either report beta-adjusted returns alongside the raw ones
or state the exposure explicitly — but do not claim market neutrality on the strength of
dollar neutrality. See `results/universe_*/10_rolling_beta.png`.

### Not in git

`preregistration.md` exists and predates the backtest — the file was last written
2026-08-26 20:16 and the full run started 2026-08-27 01:07, so the ordering is right — but
the project is **not a git repository**, and `manifest.json` records the warning: *"not a
git repository — the pre-registration cannot be timestamped as the README requires."*

A filesystem timestamp is weaker evidence than a commit hash, because it is trivially
mutable. Initialising a repository now would produce a commit dated *after* the backtest
ran, which is worse than no commit: it would look like a timestamp and not be one. The
honest options are to state the filesystem ordering as the evidence and explain why there
is no hash, or to have a third party attest to having seen the document before the run.

The pre-registration's own header fields — *Date committed* and *Git commit hash* — are
still unfilled, as is the sign-off block. Those are the author's to complete. §7, the
deviations log, is filled in.

### Other limitations, as pre-registered

- **Effective sample.** 584 independent five-day periods, not 2.3M stock-days. Section 10.
- **Intraday path data.** Daily bars, not minute bars. Section 8.
- **Live sample length.** 15 weeks cannot establish significance. Section 9.
- **Universe B is research-only until sub-$5 shorting is verified.** Section 9.

---

## 14. Deviations from the pre-registration

Transcribed into `preregistration.md` §7 with dates, which is the authoritative copy — it
carries two additional entries covering the reporting columns added to `summary.csv` and
the regeneration of `results/`, plus notes on two items that turned out to predate the
pre-registration rather than deviate from it. The summary below is the same list. The log
being non-empty is not a failure; an unrecorded change would be.

| Change | Reason | Before or after seeing results? |
|---|---|---|
| Universe A membership is point-in-time S&P 500 rather than "top 500 by market cap" | Point-in-time S&P constituents are reconstructible; a point-in-time top-500-by-cap ranking is not, without a share-count history the free data does not provide. The S&P set is the stricter, more defensible choice. | Before |
| Universe A `cap_source` is `dollar_volume_proxy` for the borrow size term only | The share-count download is the slow path, and it affects only the size input to the borrow model, not membership. | Before |
| Three portfolio configurations (top 10, top 20, decile) rather than two, giving 80 trials rather than the 40 predicted | The README requires both top 10 and top 20 to be tested, plus the decile comparison. The deflated Sharpe is computed against the true count of 80, so the correction is stricter, not looser. | Before |
| Runs halt at 1% of starting capital ("ruin") | Below that threshold, positions round to zero shares and returns are rounding noise. The halt date is recorded and reported per row. | Before |
| MFE study ran on daily bars, not Alpaca intraday | The credentials in the environment are rejected (HTTP 401). Output is labelled `daily_bars` throughout. | During |
| No take-profit variant tested | Optional in the README; adding trials to a sweep with zero net deflated Sharpe everywhere has no upside. | After |
| Universe B bounce-filter re-test **not** run | It would be a post-hoc specification added after seeing an unexpected result, which §5 of the pre-registration forbids. Logged as further work in section 3.4. | After |

---

## 15. Conclusion

**The hypothesis is not supported as pre-registered, and the study is more useful for it.**

Predicted and confirmed:

- Short-term reversal is present gross in both universes and much larger in the illiquid
  one — 66.2 bps against 10.5 bps per five-day period.
- It does not survive realistic costs. Net Sharpe is negative in 79 of 80 configurations,
  and the deflated Sharpe probability on net returns is zero in all 80.
- The gross and net optimal holding periods sit at opposite ends of the tested range,
  confirming that costs rather than signal decay are the binding constraint.
- Capacity in the illiquid universe is limited not by degrading returns but by the
  liquidity cap refusing to deploy capital at all — 0.2% utilisation at $100M.
- Median MFE plateaus at day 4–5, independently justifying `k = 5`.
- 39 of 40 illiquid configurations do not merely underperform with costs on; they go to
  zero and halt.

Predicted and refuted:

- **Reversal is not monotone in illiquidity within either universe.** The pre-registered
  mechanism test fails. The between-universe ordering is strong, but that is a weaker test
  than the one committed to in advance, and substituting it now would be a post-hoc rescue.
- **The friction is spread, not borrow.** Both the README and the pre-registration frame
  hard-to-borrow small caps as the mechanism that destroys the strategy. Borrow is 3–14% of
  total cost; the half-spread is 61–77%. The limits-to-arbitrage conclusion survives; its
  stated cause does not.
- **The bid-ask bounce contribution in the illiquid universe is approximately zero**,
  against a predicted 1.0 Sharpe — the study's most surprising result, most likely because
  the dollar-volume filter already removed the affected names.
- Gross Sharpe was over-predicted roughly twofold and hit rate by three to four points
  everywhere; net Sharpe was over-predicted by about one full point in Universe A and two
  in Universe B.

Not yet known: everything about the live track. The core result the project was designed
around — live P&L against costs-off and costs-on backtests over the same window — requires
trades that have not been made.

Until then, this is a complete backtest with a falsified mechanism test, an inverted cost
attribution, and a survivorship problem — quantified at zero delistings in eleven years —
in the universe that produces its largest effect.

That is a better presentation than a strategy that simply worked.
