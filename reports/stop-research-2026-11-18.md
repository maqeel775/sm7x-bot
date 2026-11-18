# Wider initial stops: 18 November 2026

The setting chosen in development (minimum stop 1.2%) was **better than the
live 0.4% in both periods, but still lost money**, so it fails the
pre-registered acceptance test. Script: `backend/app/bot/stop_research.py`.
Risk stays 2.50 USDT per trade: a wider stop means a smaller position, and the
1.5R target and room filter move with the stop.

| Setting | Dev trades | Dev win % | Dev exp. | Holdout trades | Holdout win % | Holdout net | Holdout exp. | Holdout @0.05% |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| min 0.4% / 1 ATR (live) | 283 | 32.2 | -0.644 | 256 | 35.2 | -100.21 | -0.392 | -149.28 |
| min 0.8% / 1 ATR | 170 | 38.2 | -0.358 | 156 | 34.0 | -66.13 | -0.424 | -92.11 |
| **min 1.2% / 1 ATR** | 98 | 48.0 | **-0.088** | 83 | 41.0 | -21.33 | **-0.257** | -28.94 |
| min 0.4% / 1.5 ATR | 283 | 32.2 | -0.645 | 256 | 35.2 | -101.00 | -0.395 | -149.94 |
| min 0.4% / 2 ATR | 279 | 32.6 | -0.617 | 254 | 35.4 | -99.40 | -0.391 | -150.72 |

- Raising the ATR multiple changes almost nothing. On 3-minute candles, ATR is
  usually smaller than the 0.4% floor.
- A 1.2% floor raised the win rate (41–48%) and cut the loss per trade in both
  periods and at both slippage levels. It also took about a third of the trades,
  because the larger target fails the room filter more often.
- It is a loss reducer, not a profitable setup. It is suitable as a testnet
  setting (`BOT_MIN_STOP_LOSS_PERCENT=1.2`), not as evidence for live trading.
