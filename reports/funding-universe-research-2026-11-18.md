# Funding fade on the 50-symbol universe: 18 November 2026

**Failed.** On 50 symbols, the funding-fade rule lost money in both periods.
Its near break-even result on 5 symbols did not hold. The live bot logic was
not changed.

## Method

The rule, exits, risk and periods are unchanged from
`signal-research-2026-11-18.md`. Only the universe differs: today's top 50
USDT perpetuals by turnover. Higher-turnover symbols get priority when more
signals arrive than there are free slots. DGAIUSDT was skipped in the holdout
because its candle history was incomplete, which left 49 symbols for that
period. Script: `backend/app/bot/funding_universe_research.py`.

## Results (56 days each, USDT)

| Period | Trades | Win % | Net @0.02% | Exp./trade | Net @0.05% | Positive fortnights |
|---|---:|---:|---:|---:|---:|---:|
| Development | 301 | 39.9 | -65.91 | -0.219 | -86.28 | 0 / 4 |
| Holdout | 279 | 41.9 | -37.61 | -0.135 | -63.93 | 2 / 4 |

With about 6–7 times more trades, the win rate fell from roughly 50% to about
40%. Losses appeared in every period. The earlier 5-symbol result was noise
from a small sample. Choosing symbols by today's turnover should flatter the
results, and the rule failed anyway.

## Overall conclusion of today's research

Every pre-registered idea lost money after costs. The table below shows
holdout expectancy per trade at 0.02% slippage:

| Setup | Exp./trade (USDT) |
|---|---:|
| Live 3m cross + risk_reward_v1 | -0.392 |
| Best entry filter (15m confirm) | -0.009, but worse than baseline in development |
| 3m limit (maker) entry | -0.305 |
| 15m cross, limit entry | -0.408 |
| Relative strength (5 symbols) | -0.274 |
| Funding fade (5 symbols) | -0.064 |
| Funding fade (50 symbols) | -0.135 |

No candidate earned a live or testnet change. Further parameter tweaks on these
same ideas would risk fitting noise.
