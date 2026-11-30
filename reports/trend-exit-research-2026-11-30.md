# Trend 4h exits: why the stop losses felt so large (2026-11-30)

## Question
Live Trend 4h trades kept losing a full stop (NEAR −394, AVAX −386, SHIB1000 −381 on Bybit), while
the winners were small. Is the stop too wide, or is something else wrong?

## Live evidence (25–29 Nov, 3 Demo exchanges)
- Every full stop came from a trade that never reached +1%, so it was never half-closed.
- Winners were closed early: half at +1%, and the rest as soon as it was net positive 60 minutes
  later. They averaged about 0.2R, while each stop cost 1R (0.25% of equity).

## Method
`backend/app/bot/trend_exit_research.py` (re-run: `.venv/bin/python -m app.bot.trend_exit_research`):

**Data and period**
- Bybit public 4h and 1h klines for the 30 trend coins.
- Trades from 2024-06-01 to 2026-11-30.

**Entry, sizing and slot limit**
- Live entry rules, using the same `trend` indicator functions as the bot.
- Fill at the next 4h open.
- Risk 1R per trade, with notional capped at 300R.
- At most 4 open positions, as in live.

**Costs**
- 0.055% taker fee.
- 0.05% slippage on each fill.
- Funding is ignored.

**How each bar is handled**
- Exits are managed on 1h bars.
- Inside a bar, the stop is checked before any profit level (pessimistic).

## Results (R = planned loss per trade)

| Exit rule | Trades | Win | Avg win | Avg loss | Total | Max drawdown | 2024 / 2025 / 2026 |
|---|---|---|---|---|---|---|---|
| A: half +1%, rest after 60 min, breakeven at 1R (Demo until today) | 1562 | 81% | 0.20 | −1.01 | **−41.3R** | 44.4R | −6.4 / −6.8 / −25.8 |
| B: stop + trend flip only | 532 | 30% | 2.33 | −0.89 | +45.2R | 33.2R | −14.9 / +42.1 / +20.3 |
| **C: breakeven at 1R + trend flip (Demo from today)** | 617 | 39% | 1.91 | −0.77 | **+170.0R** | 29.3R | +84.5 / +62.5 / +24.2 |
| F: as A, stop 1.5 ATR | 1597 | 77% | 0.27 | −1.03 | −58.3R | 69.3R | −3.9 / −9.4 / −46.6 |
| G: as A, stop 1 ATR | 1625 | 69% | 0.38 | −1.06 | −108.0R | 110.6R | −21.4 / −27.4 / −63.0 |
| I: half +2%, breakeven on half, rest to flip | 936 | 72% | 0.48 | −1.02 | +61.8R | 23.3R | +35.5 / +23.6 / +3.3 |
| J: as A, close if no +1% within 12 h | 1617 | 68% | 0.19 | −0.50 | −56.7R | 58.0R | −12.2 / −4.3 / −39.7 |
| L: half at 1R, breakeven on half, rest to flip | 617 | 54% | 1.17 | −1.02 | +96.6R | 24.9R | +41.8 / +53.1 / +8.0 |
| M: C + trail 3 ATR after 1R | 764 | 45% | 1.27 | −0.86 | +65.9R | 26.6R | +15.0 / +57.7 / −3.2 |
| N: C + trail 2 ATR after 1R | 852 | 51% | 1.04 | −0.99 | +49.1R | 33.9R | +9.7 / +57.2 / −14.5 |
| Q: half +3%, breakeven on half, rest to flip | 778 | 63% | 0.76 | −1.01 | +76.7R | 32.4R | +42.3 / +40.1 / −4.6 |

Rule A's profile (wins about +0.2R, losses −1R) matches the live trades, which supports the simulation.

## Findings
- **The stop size is not the problem; early profit-taking is.** Rule A lost in every year.
- **Tighter stops make it worse.** At 1.5 ATR and 1 ATR, more trades hit their stop on ordinary
  pullbacks.
- **C is best and positive in every year.** C means breakeven after +1R, then hold until the 4h
  Supertrend turns. Only 39% of trades win, so runs of up to 8 full stops in a row happened in the
  test.
- **The USDT size of a stop does not change with C.** It is set by `BOT_TREND_RISK_PERCENT` (0.25%).
  Lowering that setting scales every loss and every win by the same factor.

## Decision
- Approved by the user on 2026-11-30.
- On Demo, `BOT_TREND_HALF_PROFIT_PERCENT=0` and `BOT_TREND_REST_CLOSE_MINUTES=0` (rule C).
- Breakeven at +1R, the 2 ATR exchange stop and the trend-flip exit are unchanged.
