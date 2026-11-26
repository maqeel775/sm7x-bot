# Main strategy: does the entry predict direction? (26 November 2026)

**No.** After 478 real main-strategy entries from the last 21 days, price reached 1R against the trade more often than 1R in its favour. The win rate of 70–80% comes from the exits, not from the entry signal. Script: `backend/app/bot/main_edge_check.py`.

## Method

- **Distance:** for each closed trade, d is the distance from entry to the initial stop. The median d is 1.04% of price.
- **Race:** on Bybit mainnet 1m candles, check which level price touches first within 120 minutes: entry + k·d in the trade's direction, or entry − k·d.
- **Drift:** separately, measure where price stands 5, 15, 30 and 60 minutes after entry, in units of d.

## Results

| Group | Trades | Reached +0.5R first | Reached +1R first | After 30 min | After 60 min |
|---|---:|---:|---:|---:|---:|
| All | 478 | 50.6% | 44.9% | -0.15R | -0.15R |
| Bybit | 395 | 51.8% | 45.2% | -0.17R | -0.17R |
| WEEX | 71 | 40.0% | 40.0% | -0.11R | -0.10R |
| Buy | 353 | 51.7% | 45.4% | -0.16R | -0.18R |
| Sell | 125 | 47.6% | 43.2% | -0.13R | -0.08R |
| First half of the period | 212 | 55.9% | 43.8% | -0.34R | -0.43R |
| Second half of the period | 266 | 46.4% | 45.8% | -0.00R | +0.06R |

BingX is left out of the table: it has only 12 usable trades.

## Reading

The perp/spot gap does not tell which way price moves next; after an entry, either direction is about equally likely. The early trail then books a small gain on roughly half the trades, while the rest run to the full stop. That gives a high win rate, but losses about four times the size of the wins, and fees on every trade. With no edge in the entry, changing the exit only moves the loss around; it cannot remove it. The earlier trail replay (`bybit-trail-replay.json`) agrees: a fixed 1R target won only 35% of trades.
