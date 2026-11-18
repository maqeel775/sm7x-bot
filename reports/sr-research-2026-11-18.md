# Support/resistance (swing pivot) stops: 18 November 2026

**Swing-pivot stops did worse than both the live stop and a fixed 1.2% floor.**
No candidate made money. Script: `backend/app/bot/sr_research.py`, with no-look-ahead
tests in `tests/test_sr_research.py`.

How the pivot stop is set: below the most recent confirmed swing low (long) or
above the swing high (short), with a 0.1 ATR buffer. The search covers 48 bars,
and stops more than 3% away are skipped. Risk stays 2.50 USDT per trade.

| Stop | Dev trades | Dev win % | Dev exp. | Holdout trades | Holdout win % | Holdout net | Holdout exp. |
|---|---:|---:|---:|---:|---:|---:|---:|
| Live 5-candle structure | 283 | 32.2 | -0.644 | 256 | 35.2 | -100.21 | -0.392 |
| **Fixed 1.2% floor** | 98 | 48.0 | **-0.088** | 83 | 41.0 | -21.33 | **-0.257** |
| 15m swing pivot | 209 | 32.1 | -0.598 | 184 | 31.5 | -100.47 | -0.546 |
| 1h swing pivot | 121 | 25.6 | -0.607 | 92 | 30.4 | -58.17 | -0.632 |

Pivot stops lowered the win rate. The nearest swing level is where many traders
place their stops, so price often sweeps just past it. A plain wider floor
(1.2%) was the best stop in both periods, but it still did not turn the setup
profitable.
