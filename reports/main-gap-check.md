# Main strategy: maximum perp-spot gap (25 November 2026)

## Question
The perp-spot reference strategy lost 4,757.87 USDT over 448 closed Demo trades
(Bybit 372, WEEX 52, BingX 24; 20-25 Nov UTC). Which pre-entry check, if any,
separates the losing entries?

## Data
Every closed main-strategy trade with a known P&L. For each entry: the move from the
perp entry quote to the spot reference in the trade's direction (the "gap"), stop
distance, ATR, RSI, entry-quote spread, time since the last stop on the same coin and
side, and recent trades on the coin. R = P&L / planned stop loss.

## Gap at entry (all 448 trades)

| Gap | Trades | Win % | Net USDT | Avg R |
|---|---:|---:|---:|---:|
| 1.0-1.5% | 81 | 85 | +786 | +0.10 |
| 1.5-2.0% | 110 | 64 | -2,472 | -0.18 |
| 2.0-3.0% | 106 | 74 | -1,906 | -0.07 |
| 3%+ | 151 | 71 | -1,167 | -0.07 |

Large gaps persist for hours (for example INIT perp about 2% above spot on 25 Nov)
instead of closing, so the trades keep reaching their stops.

## Chronological check
Discovery: first 224 trades (20 Nov 01:06 - 23 Nov 08:18 UTC).
Test: last 224 trades (23 Nov 08:36 - 25 Nov 07:57 UTC).

| Check | Discovery | Test |
|---|---|---|
| None | -1,680 (224) | -3,078 (224, avg R -0.12) |
| Gap <= 1.5% | +694 (50) | **+93 (31, avg R +0.08)** |
| Trades the gap check removes | -2,373 (174) | -3,171 (193) |
| Spread <= 0.05% | +145 (118) | -1,008 (122) |
| No re-entry within 30 min of a stop | -938 (197) | -2,076 (172) |

Only the gap check held in the test half. The threshold is sensitive (gap <= 1.75%
gave -544 in the test half) and the kept sample is small, so the edge is thin. It cuts
entries from about 85 to about 15 per day across the three Demo accounts.

## Change
`BOT_MAX_REFERENCE_GAP_PERCENT=1.5` (Demo): the scan skips candidates whose gap exceeds
1.5% and records them as `reference_gap_too_wide`. 0 disables the check. Review the
kept trades on new data before relying on it.

## Follow-up: minimum 24h volume (same 448 trades)

| 24h volume | Trades | Net USDT | Avg R, test half |
|---|---:|---:|---:|
| < 1M | 43 | -586 | -0.24 |
| 1-5M | 73 | -1,272 | -0.22 |
| 5-20M | 269 | -1,933 | -0.06 |
| 20-50M | 63 | -968 | -0.05 |

With the gap check, 5-20M coins made +721 (40 trades) and coins under 5M +37 (39).
`BOT_MIN_TURNOVER_USDT=5000000` (Demo) skips coins below 5M USDT 24h volume,
recorded as `low_volume`. It does not add BingX trades: BingX Demo books are thin
even for 5-20M coins, which its depth check rejects.

## Follow-up: volume relative to position size (25 Nov 2026, 456 trades)
With the gap check, the fixed 5M floor kept 45 trades (+736, all Bybit) and left
WEEX with no tradable coins. Requiring 24h volume of at least 50x the position
value kept 83 trades (+884; halves +423 / +462): Bybit 71 (+886), WEEX 12 (-2).
100x kept 72 (+787); no volume check kept 84 (+773). Demo now uses
`BOT_MIN_TURNOVER_MULTIPLE=50` and `BOT_MIN_TURNOVER_USDT=0`; entries that fail
are recorded as `low_volume_for_size`. The exit depth check on WEEX and BingX
still rejects books too thin for the first trailing exit.
