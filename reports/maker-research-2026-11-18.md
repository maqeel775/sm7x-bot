# Timeframe and limit (maker) entries: 18 November 2026

**No candidate passed the pre-registered test.** The live bot logic was not changed.

## Question

Can lower entry costs (a resting limit order that pays maker fees) or a larger
signal timeframe turn the current cross + `risk_reward_v1` setup profitable?

## Method (fixed before reading results; see `backend/app/bot/maker_research.py`)

- Signals: EMA9/21 cross on 3m, 15m and 60m candles, with the existing hourly
  EMA50, RSI, volume and structural `risk_reward_v1` exit rules.
- Entry types:
  - **Market:** next-minute open, 0.055% taker fee plus slippage.
  - **Limit:** order rests at the signal close for one signal candle and pays
    the 0.02% maker fee with no slippage. It fills only if price trades
    **strictly through** the limit, which models adverse selection.
  - Exits are always taker orders.
- Hold limit: 2h for 3m and 15m signals, 6h for 60m signals. Data covers the
  same 5 symbols. Development is 22 Sep–17 Nov; the holdout is 28 Jul–22 Sep.
- **Acceptance rule:** take the candidate with the best development expectancy
  (at least 40 trades). In the holdout it needs at least 40 trades, an
  expectancy better than the 3m market baseline, and a profit at both 0.02%
  and 0.05% slippage.

The 3m market baseline reproduces the earlier -182.34 USDT development result,
which confirms that the market-entry replay is unchanged.

## Results (56 days each, USDT)

| Candidate | Dev trades | Dev net | Dev exp. | Holdout trades | Holdout win % | Holdout net | Holdout exp. | Holdout @0.05% |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 3m market (live) | 283 | -182.34 | -0.644 | 256 | 35.2 | -100.21 | -0.392 | -149.28 |
| **3m limit** | 264 | -133.81 | -0.507 | 237 | 36.3 | -72.28 | **-0.305** | -95.87 |
| 15m market | 48 | -28.75 | -0.599 | 33 | 27.3 | -10.66 | -0.323 | -15.54 |
| 15m limit | 45 | -19.04 | **-0.423** | 34 | 29.4 | -13.86 | -0.408 | -16.72 |
| 60m market | 1 | -0.41 | n/a | 0 | – | 0 | – | 0 |
| 60m limit | 1 | -0.35 | n/a | 0 | – | 0 | – | 0 |

Development selected 15m limit. In the holdout it was worse than the baseline
and lost money, so **it fails the acceptance rule.** The 60m cross with the
20-hour target-room filter almost never trades, so it cannot be judged.

## What is consistent

A 3m limit entry beat the 3m market entry on expectancy in all four cases
(both periods, both slippage levels). It cut the total loss by 27–36%, and
roughly a third of limit orders never filled. This is real cost saving, but
**the setup still loses money.** Cheaper entries alone do not make this
signal profitable.

## Conclusion

Neither a larger timeframe nor maker entries produced a profitable version of
the EMA-cross signal. A further gain needs a different signal idea, such as
funding-rate extremes or relative strength. Each one should go through the same
fresh-data and stress test before any live change.

## Reproduce

```sh
cd backend
.venv/bin/python -m unittest tests.test_limit_entry tests.test_entry_research
.venv/bin/python -m app.bot.maker_research
```

Raw numbers: `reports/maker-research.json`. The replay's limit fill is still
an approximation. It ignores queue position, partial fills and post-only
rejections, so real maker fills may be fewer or worse.
