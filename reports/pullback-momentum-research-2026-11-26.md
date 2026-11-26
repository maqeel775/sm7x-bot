# Two new strategy ideas vs the live trend strategy (26 November 2026)

**Neither idea beats the live trend strategy once the bot's slot limit applies.** No bot settings were changed.

## Method

The rules below were fixed before any result was read. Script: `backend/app/bot/pullback_momentum_research.py`.

- **Data:** Bybit 4h candles and funding history for the 30 trend coins.
- **Periods:** development 2021–2024; holdout 2025 to Nov 2026.
- **Costs:** taker fee 0.055% per side, slippage 0.02% per side (0.05% for the stress run), and funding.
- **Risk:** every trade risks 1R, a stop 2 ATR away. At most 4 positions are open at a time.
- **A. Pullback:** a mean-reversion trade in the direction of the trend.
  - Trend comes from the EMA200.
  - Entry when RSI(2) is above 90 (short in a downtrend) or below 10 (long in an uptrend).
  - Exit when price crosses back over the SMA5, after 10 candles, or at the stop.
- **B. Momentum ranking:**
  - Every day, rank the 30 coins by their 14-day return.
  - Long the top 3 and short the bottom 3.
  - Hold each position 7 days, or until the stop.
- **Live trend:** Supertrend flip with the EMA200 filter, half closed at +1%, and stop to breakeven at 1R. Rest close was not modelled.

## Results (R = one unit of planned risk, 0.02% slippage)

| Strategy | Period | Trades | Win % | Avg win | Avg loss | Total | Per trade | Max drawdown |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| A pullback | dev | 4336 | 61.6 | +0.32R | -0.63R | -199.9R | -0.046R | 224R |
| A pullback | holdout | 2711 | 59.6 | +0.34R | -0.65R | -171.0R | -0.063R | 184R |
| B momentum (6 slots, daily) | dev | 1704 | 34.7 | +2.20R | -0.97R | +229.5R | +0.135R | 61R |
| B momentum (6 slots, daily) | holdout | 952 | 34.0 | +1.98R | -0.96R | +41.5R | +0.044R | 65R |
| B momentum (weekly, 6 legs) | holdout | 594 | 31.5 | +2.31R | -0.96R | +40.8R | +0.069R | 61R |
| Live trend | dev | 901 | 47.2 | +0.78R | -0.63R | +33.0R | +0.037R | 52R |
| Live trend | holdout | 497 | 51.7 | +0.73R | -0.66R | +29.5R | +0.059R | 27R |

## Reading

- **A fails.** It wins about 60% of trades, but its average loss is about twice its average win. That is the same pattern that makes the main strategy lose money.
- **B has some edge on paper, but it is weak:**
  - **Survivorship bias:** most of its profit comes from longs, on a list of coins picked because they are large today. That flatters longs.
  - **Weak shorts:** the short side made only +0.017R per trade in the holdout.
  - **Uneven months:** in the holdout, only 11 of 23 months were positive.
  - **Low win rate:** it wins about a third of its trades and gives back up to 65R in a drawdown.
  - **Not ahead of the live trend:** with a realistic slot limit, its +0.04 to +0.07R per trade is about the same as the live trend.

## Follow-up: BTC filter on the live trend strategy

An altcoin trend trade is kept only when BTC's 4h Supertrend on the same signal candle points the same way. BTC's own trades are unchanged. The same costs and periods apply as above, with at most 4 open positions. Script: `backend/app/bot/trend_btc_filter_research.py`.

| Version | Slippage | Period | Trades | Total | Per trade | Max drawdown |
|---|---|---|---:|---:|---:|---:|
| Live trend | 0.02% | dev | 901 | +33.0R | +0.037R | 52.4R |
| BTC filter | 0.02% | dev | 704 | +71.6R | +0.102R | 35.0R |
| Live trend | 0.02% | holdout | 497 | +29.5R | +0.059R | 27.3R |
| BTC filter | 0.02% | holdout | 394 | +30.4R | +0.077R | 23.5R |
| Live trend | 0.05% | holdout | 492 | +31.8R | +0.065R | 21.6R |
| BTC filter | 0.05% | holdout | 395 | +19.8R | +0.050R | 24.6R |

**Result:**

- In development, the filter doubled profit and cut drawdown.
- In the holdout at 0.02% slippage, total profit was about the same. Profit per trade and drawdown improved slightly.
- In the holdout at 0.05% slippage, it was worse.

**Not adopted:** the filter did not improve the holdout at both slippage levels. On 25 Nov, BTC's Supertrend was UP on Bybit all day. The filter would have blocked every trend short that day: both the 04:00 winners and the 16:00 losers.

A second version that compares BTC's close with its EMA200 was weaker. Holdout total: +21.5R at 0.02% slippage and +16.3R at 0.05%.

## Follow-up: Bollinger Bands + RSI, VWAP pullback, RSI reversal (1h)

Script: `backend/app/bot/bb_vwap_rsi_research.py`.

- **Data:** Bybit 1h candles with volume for the 30 trend coins.
- **Periods:** development 2023–2024; holdout 2025 to Nov 2026.
- **Exits:** every idea uses the same exit, so only the entries are compared. The stop and the target are each 1.5 ATR away (1R), with a 24-hour maximum hold.
- **Positions:** at most 4 open.

| Idea | Holdout trades | Win % | Holdout per trade (0.02%) | Holdout total (0.02%) | Holdout total (0.05%) | Per trade before costs | Positive months |
|---|---:|---:|---:|---:|---:|---:|---:|
| Bollinger + RSI | 7516 | 49.6 | -0.111R | -833R | -1158R | -0.003R | 2 / 23 |
| VWAP pullback | 7785 | 49.9 | -0.107R | -834R | -1170R | +0.001R | 3 / 23 |
| RSI reversal | 5437 | 48.9 | -0.118R | -639R | -857R | -0.018R | 0 / 23 |

**Result:** all three ideas win about half their trades, which is no better than a coin toss. Even before fees, none made money; VWAP was the least bad, at about zero. Development results were similar. None was adopted.
