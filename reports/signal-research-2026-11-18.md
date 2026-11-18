# New signal ideas: funding-rate fade and relative strength (18 November 2026)

**Neither idea passed the pre-registered test.** The live bot logic was not changed.

## Method (fixed before reading results; see `backend/app/bot/signal_research.py`)

- **funding_fade:** after each funding settlement, short when the settled rate
  is above both 0.01% and that symbol's 90th percentile of past settlements.
  Long when it is below both 0 and the 10th percentile. Up to 90 past
  settlements are used, with a minimum of 21.
- **rel_strength:** every 4 hours, rank the 5 symbols by 24h return. Long the
  strongest if it is up and above hourly EMA50. Short the weakest if it is down
  and below EMA50.
- **Both ideas:** market entry one minute after the signal. Stop distance is
  max(hourly ATR14, 0.5%), with a fixed 1.5R target and a 24h hold limit.
  Planned risk is 2.50 USDT, with at most 2 positions. Taker fees, historical
  funding and adverse intrabar order are modeled.
- Development is 22 Sep–17 Nov 2026; the holdout is 28 Jul–22 Sep 2026.
- **Acceptance rule:** an idea passes only if it makes money in both periods at
  both 0.02% and 0.05% slippage, with at least 20 trades in each period.

## Results (56 days each, USDT)

| Idea | Period | Trades | Win % | Net @0.02% | Exp./trade | Net @0.05% |
|---|---|---:|---:|---:|---:|---:|
| funding_fade | development | 49 | 49.0 | -5.32 | -0.109 | -19.36 |
| funding_fade | holdout | 36 | 50.0 | -2.29 | -0.064 | -5.16 |
| rel_strength | development | 248 | 38.7 | -75.53 | -0.305 | -112.55 |
| rel_strength | holdout | 258 | 41.1 | -70.64 | -0.274 | -98.95 |
| *live 3m cross (reference)* | holdout | 256 | 35.2 | -100.21 | -0.392 | -149.28 |

## Reading

- **funding_fade** is the closest to break-even of every setup tested so far.
  It wins about half its trades in both periods, and its loss per trade is
  roughly one sixth of the live setup's. It still lost money in both periods,
  and only 2 of 4 fortnights were positive in each. With about 40 trades per
  period, the difference from zero is well within noise.
- **rel_strength** lost in both periods and in 7 of 8 fortnights. Ranking only
  5 symbols gives a weak signal.

## Conclusion

No new idea made money after costs. `funding_fade` is the only lead worth any
further work. If it is pursued, test it on a much larger symbol universe for
more trades, and validate it on another unseen period before any testnet
deployment. Its current settings must not be tuned to these results.

## Reproduce

```sh
cd backend
.venv/bin/python -m unittest tests.test_signal_research
.venv/bin/python -m app.bot.signal_research
```

Raw numbers: `reports/signal-research.json`. The limitations of the earlier
reports also apply here.
