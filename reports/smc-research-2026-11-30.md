# ICT / Smart Money Concepts entries on 1h (30 November 2026)

**None of these ideas is worth running in place of the main strategy.** Of the three, only the fair
value gap (FVG) retest shows an edge before costs. After realistic costs that edge is thin
(+0.03 to +0.07R per trade), and its drawdowns are 2–4 times those of Trend 4h. No bot settings
were changed.

## Method
Script: `backend/app/bot/smc_research.py`. The rules were fixed before any result was read; they are
listed in the script's docstring.

**Data and periods**
- Bybit 1h candles for the 30 trend coins.
- Development: Jun 2024 – May 2025. Holdout: Jun 2025 – Nov 2026.

**Positions and costs**
- At most 4 open positions, one per coin.
- 0.055% fee plus 0.02% slippage on each side; 0.05% as a stress test.

**Entries and exits**
- Every entry needs the trend filter: a long only above the 1h EMA200, a short only below it.
- **FVG retest:** a limit order at the edge of a fresh 3-candle gap. The stop is beyond the first
  candle of the gap.
- **Order block retest:** a limit order at the last opposite candle before a move of at least 1.5
  ATR that breaks the 20-bar high or low. The stop is 0.1 ATR beyond that candle.
- **Liquidity sweep:** a candle trades beyond the 20-bar low (or high) but closes back inside it.
  Enter at the next open, with the stop at the sweep extreme.
- **Killzone variant:** only entries between 07:00–10:00 and 12:00–15:00 UTC.
- **Exits:** target at 2R; a maximum hold of 24 hours; the stop is checked first inside a candle.
- **No look-ahead:** on the candle where a limit order fills, the target is not counted, because
  that candle's high or low may have come before the fill. An early run without this rule showed
  FVG positive in 18 of 18 months; that result was wrong.

## Holdout results (Jun 2025 – Nov 2026)

| Idea | Trades | Win % | Per trade | Before costs | Total | Max drawdown | Positive months |
|---|---:|---:|---:|---:|---:|---:|---:|
| FVG, 0.02% slippage | 6495 | 42.6 | +0.071R | +0.261R | +461R | 67R | 13/18 |
| FVG, 0.05% slippage | 6495 | 42.4 | −0.005R | +0.261R | −33R | 130R | 9/18 |
| FVG + killzone, 0.02% | 3371 | 41.1 | +0.024R | +0.230R | +82R | 78R | 12/18 |
| FVG, maker entry, fills 0.05% through, 0.02% exit slippage | 6590 | 40.6 | +0.069R | +0.190R | +458R | 69R | 14/18 |
| FVG, maker entry, fills 0.05% through, 0.05% exit slippage | 6590 | 40.5 | +0.031R | +0.190R | +207R | 105R | 12/18 |
| Order block, 0.02% | 3822 | 37.1 | −0.074R | +0.087R | −284R | 320R | 5/18 |
| Order block + killzone, 0.02% | 1412 | 37.3 | −0.077R | +0.090R | −109R | 114R | 6/18 |
| Liquidity sweep, 0.02% | 5251 | 34.5 | −0.210R | +0.012R | −1105R | 1110R | 1/18 |
| Liquidity sweep + killzone, 0.02% | 1794 | 34.2 | −0.232R | −0.001R | −415R | 421R | 2/18 |

The two maker-entry rows were added after the first rows had been read. They test whether FVG
survives realistic order fills; they were not used to tune anything.

For comparison, Trend 4h with exit rule C (`reports/trend-exit-research-2026-11-30.md`) made about
+0.28R per trade with a 29R maximum drawdown.

## Reading
- **Liquidity sweeps** have no edge even before costs.
- **Order blocks** have very little edge before costs, and lose money after them.
- **Killzones** do not help; every idea was weaker with them.
- **FVG** has a real edge before costs (+0.19 to +0.26R per trade), but most of it goes to costs.
  The stops are tight, so fees and slippage are a large share of 1R.
  - It trades about 12 times a day, so it depends heavily on fill quality.
  - Fill quality is where the main strategy already struggled on the Demo exchanges.
  - Per trade it earns about a quarter of what Trend 4h earns, with 2–4 times the drawdown.
- Premium indicators on chart sites are built from these same price formulas; paying for them adds
  nothing a backtest can use.
