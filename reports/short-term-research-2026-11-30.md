# A faster third strategy, trading 1h setups in the 4h trend's direction (30 November 2026)

**None of the ideas works.** Before costs, every idea is at about 0R per trade, so the entries have
no edge. After fees and slippage, every version loses steadily: −0.10 to −0.20R per trade, with 0–2
positive months out of 18. The "win rate" exit profile wins about 65% of trades and still loses,
because its losses are 2.6 times its wins. Nothing was adopted.

## Method
Script: `backend/app/bot/short_term_research.py`. The rules are in its docstring and were fixed
before any result was read.

**Data and periods**
- Bybit 1h and 4h candles for the 60 coins in `trend.SYMBOLS`.
- Development: Jun 2024 – May 2025. Holdout: Jun 2025 – Nov 2026.

**Entries**
- Every trade follows the 4h regime: the Supertrend and the EMA200 side must agree, as in the
  live Trend strategy.
- **ema_pullback:** the bar dips to the 1h EMA20 and closes back beyond it.
- **rsi_dip:** RSI14 crosses back up through 40 in an uptrend (down through 60 in a downtrend).
- **breakout_1h:** the close breaks the previous 20 bars' high (or low).
- Entry is at the next 1h open.

**Exits, positions and costs**
- Two exit profiles: balanced (target 1 ATR, stop 1 ATR) and win-rate (target 0.7 ATR, stop 1.4 ATR).
- Any trade still open is closed after 12 hours.
- At most 4 positions are open at a time.
- 0.055% fee plus 0.02% slippage on each side; 0.05% as a stress test.

## Holdout results (0.02% slippage)

| Idea / exit | Trades a day | Win % | Before costs | Per trade | Total | Positive months |
|---|---:|---:|---:|---:|---:|---:|
| ema_pullback / balanced | 22.3 | 50.2 | +0.011R | −0.138R | −1679R | 0/18 |
| ema_pullback / win-rate | 22.2 | 65.2 | +0.001R | −0.106R | −1290R | 0/18 |
| rsi_dip / balanced | 12.4 | 50.0 | +0.007R | −0.134R | −910R | 2/18 |
| rsi_dip / win-rate | 12.4 | 65.4 | +0.004R | −0.097R | −659R | 1/18 |
| breakout_1h / balanced | 18.4 | 49.8 | −0.002R | −0.140R | −1414R | 1/18 |
| breakout_1h / win-rate | 19.1 | 65.6 | −0.002R | −0.102R | −1073R | 0/18 |

## Reading
- **The 4h filter does not help short trades.** It gives the 4h strategies their edge, but it adds
  none to 1h entries that are held for only a few hours.
- **Costs decide the result.** A fast strategy trades about 12–22 times a day, so fees and slippage
  turn a coin-flip entry into a steady loss.
- **A high win rate is not the same as profit.** The 65% versions lose, as the main strategy did.
- **Same as every earlier short-timeframe test:** main, pullback, Bollinger/RSI, VWAP, RSI reversal,
  FVG, order block and sweep all failed in the same way.
