"""Momentum thrust on closed 1h candles (engine HOURLY pool, own slot), since 10 Dec 2026.

- Entry: the last closed 1h candle's body (close - open) is at least BODY_ATR x ATR14 in the EMA200
  direction, and it closes in the outer CLOSE_ZONE of its range: long when close > EMA200, body up and
  the close in the top 20% of the candle; short mirrored. Market order right after the close.
- Stop, size, breakeven and the +2% close: the same as the other 1h strategies (BOT_TREND_STOP_ATR x
  1h ATR14, trend risk/margin/leverage). There is no signal exit: a trade ends at its stop, breakeven
  or profit target.

Research basis (scratchpad trendbt/r27-r31, 10 Dec 2026; rules fixed before the results): 80 coins,
Jun 2024 - Dec 2026, live exits. Alone with 1 slot: +107R (0.05% slippage), +49R (0.10%), positive in
both halves of the data. Next to the live pools with Trend 4h off: 801R vs 607R, drawdown 43R vs 33R
(0.10% slippage: 536R vs 402R, drawdown 60R vs 51R). Bodies of 1.25-1.5 ATR and a 20-30% close zone
all held up on 80 and 98 coins; 2 ATR did not. A random-entry control with the same slot lost money.
"""
from dataclasses import dataclass

from app.bot import trend

STRATEGY = "thrust_1h"
STRATEGY_1H = STRATEGY
BODY_ATR = 1.5
CLOSE_ZONE = 0.2
SYMBOLS = trend.SYMBOLS
PRIORITY = trend.PRIORITY


@dataclass
class Reading:
    """The last closed 1h candle with its EMA200 and ATR14."""
    start: int
    open: float
    high: float
    low: float
    close: float
    ema200: float
    atr: float

    @property
    def entry_side(self) -> str | None:
        span = self.high - self.low
        if span <= 0:
            return None
        body, where = self.close - self.open, (self.close - self.low) / span
        if body >= BODY_ATR * self.atr and where >= 1 - CLOSE_ZONE and self.close > self.ema200:
            return "Buy"
        if -body >= BODY_ATR * self.atr and where <= CLOSE_ZONE and self.close < self.ema200:
            return "Sell"
        return None

    def exit_due(self, side: str) -> bool:
        return False  # no signal exit: stop, breakeven or the profit target ends the trade

    def to_dict(self) -> dict:
        return dict(candle_start=self.start, open=self.open, high=self.high, low=self.low, close=self.close,
                    ema200=round(self.ema200, 10), atr=round(self.atr, 10))


def read(candles) -> Reading | None:
    """candles: closed 1h Candle objects (or rows [start, open, high, low, close]) oldest first."""
    if len(candles) < trend.MIN_BARS:
        return None
    rows = [(c.start, c.open, c.high, c.low, c.close) if hasattr(c, "start") else (int(c[0]), c[1], c[2], c[3], c[4])
            for c in candles]
    highs, lows, closes = [r[2] for r in rows], [r[3] for r in rows], [r[4] for r in rows]
    e = trend.ema(closes, trend.EMA_PERIOD)
    a = trend.atr(highs, lows, closes)
    if None in (e[-1], a[-1]) or a[-1] <= 0:
        return None
    start, open_, high, low, close = rows[-1]
    return Reading(start, open_, high, low, close, e[-1], a[-1])
