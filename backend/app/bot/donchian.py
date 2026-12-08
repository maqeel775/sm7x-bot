"""Third strategy: 4h Donchian breakout (55/20) + EMA200 on the trend coins.

Runs through the same 4h machinery as the trend strategy (app/bot/trend.py) and with its own slots:
- Entry: a closed 4h candle closes above the highest high of the previous 55 candles while it is
  above EMA200 (long), or below the lowest low of the previous 55 while below EMA200 (short).
  Market order right after the close.
- Stop: BOT_TREND_STOP_ATR x ATR14 (4h) from entry (3 since 1 Dec 2026), held on the exchange. Breakeven after +1R, as for trend.
- Exit: a closed 4h candle closes below the lowest low of the previous 20 candles (long) or above
  the highest high of the previous 20 (short).

Research basis: reports/trend-exit-research-2026-11-30.md. Its follow-up ran Jun 2024 - Nov 2026
with 4 slots, fees and slippage; result: +175R, positive in every year, in a different coin from
Trend 4h about 80% of the time.
"""
from dataclasses import dataclass

from app.bot import trend

STRATEGY = "donchian_4h"
STRATEGY_1H = "donchian_1h"  # the same rule on closed 1h candles (engine HOURLY pool)
ENTRY_BARS = 55
EXIT_BARS = 20
SYMBOLS = trend.SYMBOLS
PRIORITY = trend.PRIORITY


@dataclass
class Reading:
    """Channel levels on the last closed 4h candle (the channels exclude that candle)."""
    start: int
    close: float
    ema200: float
    atr: float
    entry_high: float
    entry_low: float
    exit_high: float
    exit_low: float

    @property
    def entry_side(self) -> str | None:
        if self.close > self.entry_high and self.close > self.ema200:
            return "Buy"
        if self.close < self.entry_low and self.close < self.ema200:
            return "Sell"
        return None

    def exit_due(self, side: str) -> bool:
        return self.close < self.exit_low if side == "Buy" else self.close > self.exit_high

    def to_dict(self) -> dict:
        return dict(candle_start=self.start, close=self.close, ema200=round(self.ema200, 10),
                    atr=round(self.atr, 10), entry_high=self.entry_high, entry_low=self.entry_low,
                    exit_high=self.exit_high, exit_low=self.exit_low)


def read(candles) -> Reading | None:
    """candles: closed 4h Candle objects (or rows) oldest first."""
    if len(candles) < trend.MIN_BARS:
        return None
    rows = [(c.start, c.high, c.low, c.close) if hasattr(c, "start") else (int(c[0]), c[2], c[3], c[4])
            for c in candles]
    highs = [r[1] for r in rows]
    lows = [r[2] for r in rows]
    closes = [r[3] for r in rows]
    e = trend.ema(closes, trend.EMA_PERIOD)
    a = trend.atr(highs, lows, closes)
    if None in (e[-1], a[-1]) or a[-1] <= 0:
        return None
    return Reading(rows[-1][0], closes[-1], e[-1], a[-1],
                   max(highs[-1 - ENTRY_BARS:-1]), min(lows[-1 - ENTRY_BARS:-1]),
                   max(highs[-1 - EXIT_BARS:-1]), min(lows[-1 - EXIT_BARS:-1]))
