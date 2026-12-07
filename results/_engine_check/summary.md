# Backtest results — numbers for findings.md

Generated 2026-09-14T13:58:38 from `backtest.py run --universe A --quick --no-prereg-check --start 2022-01-01 --end 2024-01-01 --max-tickers 150 --outdir results/_engine_check`.
Git SHA: `None`  
Pre-registration present at run time: **True**

This file is generated. It states what happened; whether it happened for the predicted reasons belongs in `findings.md`, written by hand.

## Falsification criteria

### Universe A

**1. Gross long/short spread reliably positive?**  Decile long-short = -10.5 bps per 5-day period (t = -0.6); primary configuration gross Sharpe = -0.50. Decile means monotone in the signal: False.

**2. Does reversal strengthen as liquidity worsens?**  Spearman rho across Amihud buckets = +0.20; monotone increasing: False. If this is not positive, the liquidity-provision mechanism is wrong even where the P&L is positive.

**3. Does the effect survive realistic costs at meaningful capacity?**  Primary net Sharpe = -1.76; costs consumed 290% of absolute gross P&L, an annualised drag of 15.0%. See `universe_A/06_capacity_curve.csv`.

**Bid-ask bounce.** Gross Sharpe lost by skipping a day (the untradeable part): UA top10 +0.12

**Verification suite passed:** True (see `universe_A/verification.txt`)

## Full sweep

Every configuration run, with no filtering. Deflated Sharpe is computed against 5 trials.

| config                                 | universe   |   k | portfolio   | weighting   | signal_price   | skip_day   | costs_enabled   |   sharpe_gross |   sharpe_net |   ann_return_gross |   ann_return_net |   ann_vol_net |   max_drawdown_net |   deflated_sharpe_prob_gross |   sr0_annualised_gross |   deflated_sharpe_prob_net |   cost_drag_ann_return |   cost_pct_of_abs_gross |   annual_turnover_x_gross |   mean_capacity_utilisation |   beta_to_benchmark |   hit_rate_positions |
|:---------------------------------------|:-----------|----:|:------------|:------------|:---------------|:-----------|:----------------|---------------:|-------------:|-------------------:|-----------------:|--------------:|-------------------:|-----------------------------:|-----------------------:|---------------------------:|-----------------------:|------------------------:|--------------------------:|----------------------------:|--------------------:|---------------------:|
| UA_k5_top10_equal_close_skip_costsON   | A          |   5 | top10       | equal       | close          | True       | True            |         -0.318 |       -1.460 |             -0.075 |           -0.259 |         0.192 |             -0.501 |                        0.237 |                  0.195 |                      0.011 |                  0.184 |                   5.489 |                    87.295 |                       0.999 |               0.115 |                0.500 |
| UA_k5_top10_equal_hl2_skip_costsON     | A          |   5 | top10       | equal       | hl2            | True       | True            |         -0.633 |       -1.755 |             -0.129 |           -0.300 |         0.192 |             -0.518 |                        0.124 |                  0.195 |                      0.004 |                  0.170 |                   2.304 |                    86.292 |                       0.999 |               0.102 |                0.494 |
| UA_k5_top10_equal_close_noskip_costsON | A          |   5 | top10       | equal       | close          | False      | True            |         -0.201 |       -1.326 |             -0.056 |           -0.244 |         0.196 |             -0.504 |                        0.291 |                  0.195 |                      0.017 |                  0.188 |                  11.551 |                    87.425 |                       0.999 |               0.112 |                0.492 |
| UA_k5_top10_equal_hl2_noskip_costsON   | A          |   5 | top10       | equal       | hl2            | False      | True            |         -0.446 |       -1.547 |             -0.099 |           -0.276 |         0.196 |             -0.517 |                        0.186 |                  0.195 |                      0.008 |                  0.177 |                   3.578 |                    86.415 |                       0.999 |               0.099 |                0.490 |
| UA_k5_top20_equal_close_skip_costsOFF  | A          |   5 | top20       | equal       | close          | True       | False           |         -0.502 |       -0.502 |             -0.074 |           -0.074 |         0.135 |             -0.270 |                        0.166 |                  0.195 |                      0.168 |                  0.000 |                   0.000 |                    72.114 |                       0.998 |               0.081 |                0.494 |

Full detail for every column is in `summary.csv`.

## Required disclosures

- **Survivorship.** yfinance returns surviving tickers only. The long leg buys large decliners, and decliners that continued to zero have been deleted from the data, so the long side looks better than reality. Small-cap long-leg returns here are not achievable.
- **Effective sample size.** Stock-days are cross-sectionally correlated. The effective sample is closer to the number of days, and arguably to the number of distinct market regimes. No standard error assuming independent stock-days is reported anywhere in this output.
- **Point-in-time membership.** See `manifest.json` -> `universes.*.universe.membership_is_pit` and `cap_source`.
- **Delisting.** Names whose data ends mid-hold are force-exited under the policy in `manifest.json`; the count is in each run's notes as `forced_exits_delisting`.
