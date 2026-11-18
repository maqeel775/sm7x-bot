# Futures exit research — 18 November 2026 (Pakistan)

No tested replacement passed this screening. The current testnet bot was left running at the user's request; this work changes no worker settings or execution code.

## Observed problem

At the initial database review, 44 closed trades had 17 winners, average winner 0.9329 USDT, average loser -4.0176 USDT, and total -92.6165 USDT. This combines different settings and is not a controlled strategy test.

The more recent cloud-worker subset (closed trades since 17 November 17:24 UTC at that snapshot) contained 17 trades: 8 wins, average win 0.2959 USDT, average loss -2.1327 USDT, net -16.8270 USDT. One average loss erased about 7.2 average wins. With those average outcomes, break-even would require about 87.8% wins. These are descriptive sample statistics, not future probabilities.

The two investigated AAVE/UNI losing trades never reached their trailing activation prices. Their filled exits were Bybit StopLoss orders. Removing a fixed TP was therefore not the explanation for those particular losses. Early, narrow trailing can still compress winning trades; fixing exits alone does not establish a profitable entry signal.

## Reproducible comparison

From `backend`, run:

```sh
.venv/bin/python -m unittest tests.test_exit_research tests.test_risk_sizing tests.test_hold_limit
.venv/bin/python -m app.bot.exit_research --end 2026-11-17
```

Data: Bybit mainnet USDT perpetual minute candles, BTC/ETH/SOL/XRP/ADA. Each symbol has 44,640 complete candles including three warmup days, and 84 funding settlements over the study period. Public data only; no exchange credentials or orders. Cache: `/tmp/sm7x-exit-research`; numerical output: `exit-research.json` alongside this report.

- Development window: 20 October–3 November UTC, end exclusive.
- Chronological holdout: 3–17 November UTC, end exclusive. Four fixed candidates were compared; no parameter search was performed. Further changes based on these results need a new unseen window.
- Assumed starting equity 5,000 USDT; fixed planned risk 2.50 USDT per entry, including fees and a 0.15% execution allowance; notional cap 1,250 USDT. No compounding. Maximum two simultaneous positions, one per symbol, maximum hold 120 minutes.
- Both legs pay assumed 0.055% taker fees, plus 0.02% slippage per leg (0.05% stress case). Historical funding rates are applied at actual settlement timestamps, approximating mark price with minute open.
- Closed candles generate signals; entry occurs at the next minute open with adverse slippage. Hourly trend information uses only completed hours.
- Cross candidates approximate the current 3-minute EMA9/21, volume, RSI and hourly EMA50 setup. Stop distance is max(ATR14, 0.4% price). Tight trailing uses 0.05% distance and fee-aware activation covering 0.02% lock plus 0.02% buffer. Fixed TP is 1.5 times initial price-stop distance, **before costs**. Delayed trailing activates at 1R, follows by 0.5R, and retains a 1.5R target.
- Breakout uses 15-minute close beyond the previous 20-bar high/low, hourly trend alignment, the same stop floor, fixed 1.5R TP, and 15-minute symbol cooldown after exit.

Holdout results under adverse intraminute sequencing, with base slippage:

Correction during follow-up implementation: the first reported tight/delayed
trail numbers used an earlier simulator version that could treat a later
intrabar price equal to the open as an opening gap. Gap handling now applies
only to the first point in each path. The table and JSON were regenerated;
the earlier -171.15 tight-trail result is superseded by -144.37. This changes
simulated trailing outcomes, not recorded exchange trades or the conclusion
that all four variants failed this screening.

| Candidate | Trades | Win rate | Net USDT | Profit factor | Average win / loss USDT |
|---|---:|---:|---:|---:|---:|
| Current-style tight trail | 253 | 59.29% | -144.37 | 0.226 | 0.28 / -1.81 |
| Same cross, fixed 1.5R TP | 221 | 33.94% | -130.24 | 0.475 | 1.57 / -1.70 |
| Same cross, delayed trail | 228 | 42.54% | -148.92 | 0.341 | 0.79 / -1.73 |
| Slower breakout, fixed TP | 186 | 35.48% | -100.82 | 0.567 | 2.00 / -1.94 |

All four also lost in the development window and higher-slippage holdout. Favorable intraminute sequencing still produced holdout losses of -110.92, -126.45, -124.37 and -100.82 USDT respectively. Tight-trail win rate then rose to 59.76%, yet remained unprofitable: win rate alone is an inadequate objective.

Limitations: this is a simplified five-symbol simulation, not a replay of the running 50-symbol testnet account. Minute candles cannot establish actual tick ordering. Both open-high-low-close and open-low-high-close paths are evaluated; choosing the worse/better immediate marked outcome is an adverse/favorable sensitivity model, not a proven bound on entire strategy performance. Missing intraminute oscillations, actual spread/depth/latency, exchange tick/quantity rounding, rejections, exact settlement ordering, liquidation and historical instrument changes are not modeled. Windows start flat and force-close remaining positions at their end. Funding continuity checks reject gaps over eight hours but do not establish every possible historical schedule change. Four weeks cannot establish robustness across market regimes.

Validation: 16 tests passed, including long/short ambiguous barriers, gap stops, same-minute activation and reversal, fee/slippage effects, funding, the exact time barrier, and existing risk/hold protections.

## Useful concepts from other open-source bots

Hummingbot's Position Executor combines SL, TP, time limit and optional trailing in a triple-barrier configuration. This supports retaining a defined profit exit alongside risk/time controls; it is not evidence that a particular entry strategy is profitable. [Official documentation](https://hummingbot.org/strategies/v2-strategies/executors/positionexecutor/)

Freqtrade documents `StoplossGuard`, `MaxDrawdown`, `CooldownPeriod` and low-profit-pair protections. These can reduce repeated exposure during poor conditions; they do not manufacture positive expectancy. The user's instruction to keep this testnet run active was respected; no new guard was enabled. [Official documentation](https://www.freqtrade.io/en/stable/plugins/)

Freqtrade also documents backtest execution assumptions and detailed-timeframe testing. We explicitly model costs and intrabar sensitivity rather than treating candle results as exchange fills. [Backtesting documentation](https://www.freqtrade.io/en/stable/backtesting/)

Bybit exposes historical funding timestamps/rates per contract, with contract-specific funding intervals. [API documentation](https://bybit-exchange.github.io/docs/v5/market/history-fund-rate)

## Decision and next hypothesis

Do not promote any of these four variants as a profitable replacement. Fixed targets improved average winning size, but entry performance after costs remained inadequate.

The next hypothesis worth evaluating is a slower trend-pullback entry on liquid perpetuals: completed hourly trend, 15-minute pullback/reclaim, volatility-based structural stop, a target assessed **after** round-trip costs, and trailing only after meaningful favorable movement. Pair cooldown and a loss-cluster guard should be evaluated as separate controls so their effects can be measured. This is an untested research proposal, not an approved strategy or an 80–85% win-rate claim.

Require additional unseen periods, cost stress, adequate trade count and a forward paper run before changing production strategy. A minimum daily trade quota should not force entries when the signal does not meet its rules. Current testnet operation remains unchanged.
