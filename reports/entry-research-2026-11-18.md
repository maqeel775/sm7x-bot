# Entry-quality filters: 18 November 2026

**No filter passed the pre-registered test.** The live entry logic was not changed.

## Question

Could stricter entry filters on the current live setup (3-minute EMA9/21 cross,
hourly EMA50 trend, `risk_reward_v1` exits) raise expectancy, and not only the
win rate?

## Method (fixed before reading results)

- Same five Bybit mainnet perpetuals and replay engine as the earlier studies
  (`exit_research.replay`, candidate `cross_risk_reward_v1`). The engine models
  fees, funding, 0.02% and 0.05% slippage, adverse intrabar order, a fixed
  2.50 USDT risk budget, at most two positions, and a 120-minute hold limit.
- Development data: 22 Sep–17 Nov 2026. Earlier studies already used this period.
- **Fresh holdout:** 28 Jul–22 Sep 2026. No earlier study used this period.
- Each filter is applied on top of the existing signals:
  `trend_slope`, `no_chase`, `confirm_15m`, `strong_vol`, `not_choppy` and
  `combined`. `backend/app/bot/entry_research.py` defines them.
- **Acceptance rule:** take the filter with the best development expectancy.
  Recommend it only if, in the holdout, it beats the baseline's expectancy at
  0.02% slippage AND is profitable at 0.05% slippage.

## Results (56 days each, net USDT, expectancy = net per trade)

| Filter | Dev trades | Dev win % | Dev exp. | Holdout trades | Holdout win % | Holdout net | Holdout exp. | Holdout net @0.05% |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| baseline (live) | 283 | 32.2 | -0.644 | 256 | 35.2 | -100.21 | -0.392 | -149.28 |
| trend_slope | 272 | 32.4 | **-0.624** | 250 | 34.8 | -96.67 | -0.387 | -145.19 |
| no_chase | 143 | 28.7 | -0.794 | 132 | 38.6 | -36.08 | -0.273 | -54.79 |
| confirm_15m | 84 | 31.0 | -0.738 | 77 | 44.2 | -0.71 | -0.009 | -13.89 |
| strong_vol | 173 | 28.3 | -0.768 | 166 | 34.9 | -71.84 | -0.433 | -110.64 |
| not_choppy | 13 | 15.4 | -1.282 | 10 | 30.0 | -9.98 | -0.998 | -10.85 |
| combined | 46 | 19.6 | -1.059 | 48 | 39.6 | -5.79 | -0.121 | -12.22 |

Development picked `trend_slope`. In the holdout it was only about 0.005 USDT
per trade better than the baseline, and it still lost under stress slippage.
**It fails the acceptance rule.**

`confirm_15m` was close to break-even in the holdout, with a 44% win rate. In
development, however, its expectancy was worse than the baseline's. Choosing
it now, after seeing the holdout, would be selection bias. Most of its smaller
total loss comes from taking about 70% fewer trades. It is a hypothesis for a
forward test, not a validated improvement.

## Conclusion

Across 112 days, every filter lost money on this cross signal. Filtering makes
the bot trade less, which shrinks the total loss. It did not create a reliable
positive edge. The core problem is the signal itself: a 3-minute EMA cross does
not predict well enough to cover about 0.15% of round-trip costs.

## Reproduce

```sh
cd backend
.venv/bin/python -m unittest tests.test_entry_research
.venv/bin/python -m app.bot.entry_research
```

Raw numbers: `reports/entry-research.json`. Limitations are the same as in the
earlier reports: five symbols, minute OHLC data with no tick order, and no
modeled spread, depth or latency.
