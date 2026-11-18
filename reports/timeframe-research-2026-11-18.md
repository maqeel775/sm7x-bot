# Larger-timeframe futures breakout study — 18 November 2026

Larger timeframes reduced the observed loss per trade in several comparisons, but none of the seven configurations was profitable over the full 56 days. No running bot settings were changed. In particular, the server's two-hour maximum hold remains in place.

## Controlled setup

Same BTC, ETH, SOL, XRP and ADA USDT perpetual universe and execution assumptions as `exit-research-2026-11-18.md`. Closed-bar breakout beyond the preceding 20 bars; hourly EMA50 direction filter; stop max(ATR14, 0.4%); fixed target 1.5 price-risk units before costs. Five-symbol portfolio, at most two simultaneous positions, fixed 2.50 USDT risk budget including estimated costs, 1,250 USDT notional cap. A wider price stop therefore reduces quantity rather than increasing the planned dollar risk.

Only entry timeframe and maximum holding time change. The hourly trend filter and 15-minute exit cooldown stay fixed even for four-hour entries. These are controlled comparisons of this breakout design, not a search of all strategies on those timeframes. The 20-bar channel also spans more calendar time as the timeframe increases.

Seven configurations were specified before reading their results: 15m/2h hold, 30m/2h, 30m/3h, 1h/2h, 1h/6h, 4h/2h, and 4h/24h. Longer holding limits were research scenarios only.

Mainnet one-minute candles cover 22 September–17 November 2026 UTC, end exclusive, with seven warmup days per 28-day load. Each load contains 50,400 complete minutes per symbol. Four independent 14-day windows start and finish flat. The last two windows were already inspected in the earlier exit research and are **not a fresh holdout**. The earlier two windows add historical coverage, not a forward validation after selecting a winner.

Costs: 0.055% taker fee per leg, historical funding settlements, and adverse slippage of 0.02% per leg, stressed to 0.05%. Execution uses minute OHLC with adverse/favorable sequencing sensitivity. Actual spread, ticks, depth, latency, exchange quantity rounding and liquidation are not reconstructed. The details and limitations in the earlier report still apply. Finer execution data and explicit fill assumptions matter in candle backtests. [Freqtrade backtesting documentation](https://www.freqtrade.io/en/stable/backtesting/)

## Same latest 14 days as the earlier -100.82 USDT comparison

3 November–17 November UTC, base slippage, adverse intraminute sequencing:

| Entry timeframe | Maximum hold | Trades | Net USDT | Profit factor |
|---|---:|---:|---:|---:|
| 15 minutes | 2 hours | 186 | -100.82 | 0.567 |
| 30 minutes | 2 hours | 104 | -15.55 | 0.862 |
| 30 minutes | 3 hours | 103 | -16.91 | 0.854 |
| 1 hour | 2 hours | 73 | -7.55 | 0.897 |
| 1 hour | 6 hours | 68 | -4.31 | 0.944 |
| 4 hours | 2 hours | 28 | -0.76 | 0.953 |
| 4 hours | 24 hours | 21 | +0.31 | 1.013 |

The +0.31 result becomes **-0.58 USDT** at higher slippage. Its 21 trades and near-zero result provide no convincing profitability evidence. Average holding time for that configuration in this window was 737 minutes (about 12.3 hours).

## Full 56 days

These totals sum the four flat-start fortnight simulations; they are not a continuous portfolio replay across window boundaries. Net per trade prevents mistaking fewer trades alone for a better signal.

| Entry / max hold | Trades | Win rate | Base net USDT | Net per trade USDT | Stress net USDT |
|---|---:|---:|---:|---:|---:|
| 15m / 2h | 707 | 34.7% | -391.09 | -0.553 | -520.18 |
| 30m / 2h | 440 | 36.8% | -168.72 | -0.383 | -240.37 |
| 30m / 3h | 429 | 37.5% | -174.45 | -0.407 | -241.54 |
| 1h / 2h | 270 | 34.4% | -108.95 | -0.404 | -149.12 |
| 1h / 6h | 249 | 37.3% | -101.81 | -0.409 | -140.01 |
| 4h / 2h | 85 | 41.2% | -16.59 | -0.195 | -23.96 |
| 4h / 24h | 68 | 36.8% | -20.80 | -0.306 | -23.83 |

The 4h/24h base results by fortnight were -21.28, -2.34, +2.51 and +0.31 USDT. Selecting only the recent positive windows would conceal the earlier losses. Its full-period average hold was about 9.65 hours and frequency about 1.21 trades/day across this five-symbol universe. This does not satisfy a six-entry daily target; forcing extra entries would create a different, untested strategy.

## Decision

There is evidence of reduced loss in these samples, not an established positive edge. Longer holding time did not consistently help: the 4h/24h version lost more overall than 4h/2h. Do not deploy a timeframe switch merely because its absolute loss is smaller or one fortnight is slightly positive.

The user's original testnet run continues unchanged. If this research is extended, investigate entry quality and cost-adjusted expectancy with genuinely unseen periods or forward paper data, rather than choosing parameters until a positive backtest appears.

## Reproduction and validation

From `backend`:

```sh
.venv/bin/python -m unittest tests.test_timeframe_research tests.test_exit_research tests.test_risk_sizing tests.test_hold_limit
.venv/bin/python -m app.bot.timeframe_research
```

19 tests passed. New checks verify that higher-timeframe signals do not change when future data is appended, signals wait for complete candles, and an explicitly longer research holding limit does not change the default two-hour behavior. Raw results are in `timeframe-research.json`. Research code has no order-submission calls; it was run locally, not deployed to the worker.
