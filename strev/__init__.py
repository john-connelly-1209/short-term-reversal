"""Short-term cross-sectional reversal: research engine.

Modules
-------
config        parameter objects (universes, costs, backtest settings)
data          yfinance download + parquet cache, adjustment, corporate actions
universe      point-in-time universe construction (liquid / illiquid)
signals       reversal signal, skip-day handling, bounce-resistant prices
costs         commission, spread, square-root impact, endogenous borrow
portfolio     target construction: concentrated / decile, caps, weighting
engine        daily mark-to-market backtest loop (the accounting core)
metrics       summary statistics, deflated Sharpe, beta, drawdown
validation    walk-forward splits with purge and embargo
verification  shuffle test, sign flip, single-name trace
diagnostics   the plots listed in the README
live          live_log.csv I/O and the live-vs-backtest reconciliation
livesignal    today's order ticket, built by the engine's own code
mfe           maximum favorable / adverse excursion path study
"""

__all__ = [
    "config", "data", "universe", "signals", "costs", "portfolio",
    "engine", "metrics", "validation", "verification", "diagnostics",
    "live", "livesignal", "mfe",
]
