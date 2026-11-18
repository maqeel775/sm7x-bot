# Follow-ups to the near-break-even ideas: 18 November 2026

**Neither finalist passed the never-used period C (2 Jun–28 Jul 2026).** The
live bot logic was not changed. Script: `backend/app/bot/improve_research.py`;
variants and reasons were fixed before running (see its docstring).

## Results at 0.02% slippage (USDT)

| Candidate | A+B trades | A+B win % | A+B net | A+B exp. | C trades | C win % | C net | C exp. | C @0.05% |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| cross_live (1.2% stop, now live) | 181 | 44.8 | -29.98 | -0.166 | 104 | 44.2 | -20.39 | -0.196 | -27.82 |
| cross_15m | 51 | 54.9 | +4.00 | +0.078 | 17 | 41.2 | -5.76 | -0.339 | -7.24 |
| **cross_15m_limit** (finalist) | 48 | 56.2 | **+8.01** | **+0.167** | 16 | 43.8 | -2.14 | -0.134 | -2.94 |
| funding_top10 (finalist) | 237 | 36.3 | -116.26 | -0.491 | 125 | 36.8 | -53.35 | -0.427 | -68.75 |
| funding_top10_confirm | 117 | 34.2 | -62.67 | -0.536 | 70 | 35.7 | -32.65 | -0.467 | -45.06 |

Top 10 symbols by current turnover: BTC, ETH, SOL, XRP, ZEC, BREV, HYPE, NEAR, MMT, ENA.

## Reading

- **cross_15m_limit** was the first variant with a profit across periods A and B
  together (48 trades, 56% win). In period C it lost a little (-2.14) on only
  16 trades. That fails the 30-trade and profit tests. It also has the best
  expectancy of the cross family in C. Over all 168 days it made +5.87 USDT on
  64 trades, a sample far too small to separate from zero.
- **Funding fade on the top 10** was worse than on 5 coins in every period.
  Neither the universe nor the price confirmation helped. This direction is
  closed.
- A 15m trend confirm with a wide stop is the most promising lead so far. On
  50 live symbols it would trade more often than on 5, which would also give
  the forward test a usable sample. It has not passed validation.
