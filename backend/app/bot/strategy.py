"""The trading rule: follow short-term momentum in the direction of the hourly trend.

A long signal needs all of these on the signal candle that just closed
(BOT_CANDLE_MINUTES, default 1 minute):
  - 1-hour trend up: last 1-hour close above its EMA(trend_period)
  - signal-candle EMA(fast) crosses above EMA(slow)
  - RSI between rsi_long_min and rsi_long_max
  - volume above its average of the previous volume_period candles
A short signal is the mirror image. Exits are worked out from ATR by the worker.
"""

from dataclasses import dataclass

from app.bot.indicators import atr, ema, rsi


@dataclass(frozen=True)
class Candle:
    start: int  # ms
    open: float
    high: float
    low: float
    close: float
    volume: float


@dataclass(frozen=True)
class Rules:
    trend_period: int = 50
    fast_period: int = 9
    slow_period: int = 21
    rsi_period: int = 14
    rsi_long_min: float = 50
    rsi_long_max: float = 70
    rsi_short_min: float = 30
    rsi_short_max: float = 50
    volume_period: int = 20
    atr_period: int = 14


@dataclass(frozen=True)
class Signal:
    symbol: str
    side: str  # "Buy" opens a long, "Sell" opens a short
    price: float  # close of the signal candle
    atr: float
    rsi: float
    trend_ema: float
    turnover: float  # 24h turnover in USDT, used to rank signals
    candle_start: int
    structure_stop: float | None = None
    target_limit: float | None = None

    def to_dict(self) -> dict:
        return {
            "symbol": self.symbol,
            "side": self.side,
            "price": self.price,
            "atr": round(self.atr, 8),
            "rsi": round(self.rsi, 2),
            "trend_ema": round(self.trend_ema, 8),
            "turnover": round(self.turnover, 2),
            "candle_start": self.candle_start,
            "structure_stop": self.structure_stop,
            "target_limit": self.target_limit,
        }


def evaluate(symbol: str, candles_5m: list[Candle], candles_1h: list[Candle], turnover: float = 0.0, rules: Rules = Rules()) -> Signal | None:
    """A Signal when the rule fires on the last closed signal candle, otherwise None.

    candles_5m holds the signal candles (1-minute by default; the name is historical).
    """
    need_5m = max(rules.slow_period + 2, rules.rsi_period + 2, rules.atr_period + 2, rules.volume_period + 1)
    if len(candles_1h) < rules.trend_period + 1 or len(candles_5m) < need_5m:
        return None

    hourly = [c.close for c in candles_1h]
    trend = ema(hourly, rules.trend_period)[-1]
    trend_up, trend_down = hourly[-1] > trend, hourly[-1] < trend

    closes = [c.close for c in candles_5m]
    fast, slow = ema(closes, rules.fast_period), ema(closes, rules.slow_period)
    if None in (fast[-1], fast[-2], slow[-1], slow[-2]):
        return None
    crossed_up = fast[-2] <= slow[-2] and fast[-1] > slow[-1]
    crossed_down = fast[-2] >= slow[-2] and fast[-1] < slow[-1]

    strength = rsi(closes, rules.rsi_period)
    move = atr([c.high for c in candles_5m], [c.low for c in candles_5m], closes, rules.atr_period)
    volumes = [c.volume for c in candles_5m]
    average_volume = sum(volumes[-rules.volume_period - 1 : -1]) / rules.volume_period
    busy = volumes[-1] > average_volume
    if strength is None or not move or move <= 0 or not busy:
        return None

    side = None
    if trend_up and crossed_up and rules.rsi_long_min <= strength <= rules.rsi_long_max:
        side = "Buy"
    elif trend_down and crossed_down and rules.rsi_short_min <= strength <= rules.rsi_short_max:
        side = "Sell"
    if side is None:
        return None
    return Signal(symbol, side, closes[-1], move, strength, trend, turnover, candles_5m[-1].start)


def trend_pullback(symbol: str, candles: list[Candle], hourly: list[Candle],
                   turnover: float = 0.0, rules: Rules = Rules()) -> Signal | None:
    """Enter after a rejected 12-bar breakout in the direction of the hourly trend."""
    if len(candles) < max(13, rules.volume_period + 1, rules.rsi_period + 1, rules.atr_period + 1) or len(hourly) <= rules.trend_period:
        return None
    last = candles[-1]
    width = last.high - last.low
    if width <= 0:
        return None
    prior = candles[-13:-1]
    floor = min(c.low for c in prior)
    ceiling = max(c.high for c in prior)
    location = (last.close - last.low) / width
    if last.low < floor < last.close and location >= 0.7 and last.close > last.open:
        side = "Buy"
    elif last.high > ceiling > last.close and location <= 0.3 and last.close < last.open:
        side = "Sell"
    else:
        return None

    recent = candles[-rules.volume_period - 1:-1]
    average_volume = sum(c.volume for c in recent) / len(recent)
    average_range = sum(c.high - c.low for c in recent) / len(recent)
    wick = min(last.open, last.close) - last.low if side == "Buy" else last.high - max(last.open, last.close)
    if last.volume < 2 * average_volume or width < 2 * average_range or wick < width / 2:
        return None

    trend = ema([c.close for c in hourly], rules.trend_period)
    if side == "Buy" and not hourly[-1].close > trend[-1] > trend[-2]:
        return None
    if side == "Sell" and not hourly[-1].close < trend[-1] < trend[-2]:
        return None
    closes = [c.close for c in candles]
    move = atr([c.high for c in candles], [c.low for c in candles], closes, rules.atr_period)
    if not move:
        return None
    return Signal(symbol, side, last.close, move, rsi(closes, rules.rsi_period), trend[-1], turnover, last.start)


def trend_confirmed(side: str, candles: list[Candle], fast: int = 9, slow: int = 21) -> bool:
    """True when the last closed higher-timeframe candle's EMA(fast)/EMA(slow) trend
    and close both agree with the signal side. Missing data never confirms."""
    closes = [c.close for c in candles]
    quick, steady = ema(closes, fast), ema(closes, slow)
    if not closes or quick[-1] is None or steady[-1] is None:
        return False
    if side == "Buy":
        return quick[-1] > steady[-1] and closes[-1] > steady[-1]
    return quick[-1] < steady[-1] and closes[-1] < steady[-1]


def exits(signal_side: str, entry: float, atr_value: float, take_profit_atr: float, stop_loss_atr: float,
          min_take_profit_percent: float = 0.0, min_stop_loss_percent: float = 0.0) -> tuple[float, float]:
    """Take-profit and stop-loss prices for a position opened at entry.

    Each distance is the ATR multiple or the minimum percentage of the entry,
    whichever is larger.
    """
    profit = max(take_profit_atr * atr_value, entry * min_take_profit_percent / 100)
    loss = max(stop_loss_atr * atr_value, entry * min_stop_loss_percent / 100)
    if signal_side == "Buy":
        return entry + profit, entry - loss
    return entry - profit, entry + loss


def net_profit_price(side: str, entry: float, fee_rate: float, net_percent: float,
                     buffer_percent: float = 0.0) -> float:
    """Exit price for net return on entry notional after entry and exit taker fees."""
    net = (net_percent + buffer_percent) / 100
    if entry <= 0 or not 0 <= fee_rate < 1 or net < 0:
        raise ValueError("Invalid entry, fee rate or profit percentage")
    if side == "Buy":
        return entry * (1 + fee_rate + net) / (1 - fee_rate)
    return entry * (1 - fee_rate - net) / (1 + fee_rate)


def stop_loss_cost(entry: float, stop: float, fee_rate: float, slippage_percent: float) -> float:
    """Estimated stop loss per unit including both fees and execution allowance."""
    from math import isfinite

    if not all(isfinite(v) for v in (entry, stop, fee_rate, slippage_percent)):
        raise ValueError("Risk inputs must be finite")
    if entry <= 0 or stop <= 0 or not 0 <= fee_rate < 1 or not 0 <= slippage_percent < 100:
        raise ValueError("Invalid stop loss risk inputs")
    return abs(entry - stop) + fee_rate * (entry + stop) + entry * slippage_percent / 100


def bingx_reference_issue(spot, perp):
    """Reject quotes too far apart to use spot as a near-term exit target."""
    spot_mid = (spot[0] + spot[1]) / 2
    perp_mid = (perp[0] + perp[1]) / 2
    if abs(spot_mid - perp_mid) > .05 * perp_mid:
        return "reference_price_divergence"
    if spot[1] - spot[0] > .01 * spot_mid:
        return "wide_reference_spread"
    return None


def reference_gap_percent(side, spot, perp):
    """Move from the perp entry quote to the spot reference, in the trade's direction, as % of entry.
    Same prices the signal uses: Buy enters at the perp bid toward the spot bid, Sell at the perp ask
    toward the spot ask."""
    entry, reference = (perp[0], spot[0]) if side == "Buy" else (perp[1], spot[1])
    return (reference - entry if side == "Buy" else entry - reference) / entry * 100


def spot_reference_side(spot, perp):
    """At least a 0.5% cross-book dislocation. The order always belongs to the perp."""
    if perp[0] >= spot[1] * 1.005:
        return "Sell"
    if spot[0] >= perp[1] * 1.005:
        return "Buy"
    return None
