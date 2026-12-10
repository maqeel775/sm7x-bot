"""Second strategy: 4h Supertrend(10, 3) + EMA200 trend following on 80 coins (SYMBOLS).

Runs beside the main strategy on every exchange, with its own slots, sizing and exits:
- Entry: on a closed 4h candle where Supertrend flips up and the close is above EMA200 (long),
  or flips down and the close is below EMA200 (short). Market order right after the close.
- Stop: 2 x ATR14 (4h) from entry, held on the exchange from the moment of entry.
- Half profit (optional, off on Demo since 2026-11-30): once price has moved
  BOT_TREND_HALF_PROFIT_PERCENT in favour, the worker closes half the position to book that profit.
- Rest close (optional, off on Demo since 2026-11-30): BOT_TREND_REST_CLOSE_MINUTES after the half
  close, the worker closes the rest as soon as it is net positive after all fees. Both cut winners
  short; see reports/trend-exit-research-2026-11-30.md.
- Breakeven: once price has moved +1R (the stop distance) in favour, the worker closes the
  rest if price comes back to entry plus round-trip fees.
- Exit: when a closed 4h candle turns Supertrend against the position. No fixed take profit
  and no time limit.

Pure functions only; the engine does the exchange calls. Research basis:
app/bot/major_trend_research.py and reports/major-trend-*.json.
"""
import math
from dataclasses import dataclass

STRATEGY = "trend_supertrend_4h"
INTERVAL = "240"
CANDLE_MS = 4 * 60 * 60_000
BARS = 500
MIN_BARS = 260
ST_PERIOD, ST_MULT = 10, 3.0
EMA_PERIOD = 200
ATR_PERIOD = 14
STOP_ATR = 2.0  # default; live uses BOT_TREND_STOP_ATR
ENTRY_WINDOW_MS = 30 * 60_000  # only enter within 30 minutes of the 4h close
BREAKEVEN_BUFFER = 0.0005  # added to the round-trip taker fee when placing the breakeven level

# Top 30 by market cap (CoinGecko, 25 Nov 2026) with USDT perpetuals; stablecoins excluded.
TOP30 = ('BTCUSDT', 'ETHUSDT', 'BNBUSDT', 'XRPUSDT', 'SOLUSDT', 'TRXUSDT', 'HYPEUSDT', 'ZECUSDT',
         'XMRUSDT', 'DOGEUSDT', 'LINKUSDT', 'ADAUSDT', 'XLMUSDT', 'BCHUSDT', 'NEARUSDT', 'LTCUSDT',
         'CCUSDT', 'AVAXUSDT', 'UNIUSDT', 'GRAMUSDT', 'SUIUSDT', 'HBARUSDT', 'SHIB1000USDT', 'QNTUSDT',
         'TAOUSDT', 'MUSDT', '1000PEPEUSDT', 'AAVEUSDT', 'ONDOUSDT', 'ENAUSDT')
# Added 30 Nov 2026: the next 30 crypto perpetuals by Bybit 24h turnover (stocks, metals and
# stablecoins excluded). Backtest Jun 2024 - Nov 2026, trend + Donchian, 4 + 4 slots: 60 coins
# +404R / 43R max drawdown against 30 coins +345R / 55R (reports/coin-universe-2026-11-30.md).
MORE30 = ('WLFIUSDT', 'EULUSDT', 'TRUMPUSDT', 'AKEUSDT', 'PIEVERSEUSDT', 'BTWUSDT', 'ICNTUSDT', 'INJUSDT',
          'MMTUSDT', 'LITUSDT', 'ROBOUSDT', 'WLDUSDT', 'PUMPFUNUSDT', 'VVVUSDT', 'PORTALUSDT', 'INITUSDT',
          'BLURUSDT', 'ARBUSDT', 'PONSUSDT', 'OPUSDT', 'ZROUSDT', 'SEIUSDT', 'MNTUSDT', 'ACEUSDT',
          'APTUSDT', 'STRKUSDT', 'THEUSDT', 'DOTUSDT', 'FARTCOINUSDT', 'WIFUSDT')
# Added 2 Dec 2026: the next 20 by Bybit 24h turnover (same list as the backtest). Backtest Jun 2024 -
# Nov 2026, +2% close, 3 ATR stop, 4 + 4 slots: 80 coins +150R / 37R max drawdown against 60 coins
# +114R / 39R; at 0.1% slippage +77R against +47R, every year positive. More slots were worse.
NEXT20 = ('HYPERUSDT', 'VIRTUALUSDT', 'MONUSDT', 'LDOUSDT', 'ICPUSDT', 'USELESSUSDT', 'BERAUSDT', 'PENGUUSDT',
          'NIGHTUSDT', 'ATOMUSDT', 'XPLUSDT', 'TIAUSDT', 'AEROUSDT', 'PARTIUSDT', 'CRVUSDT', '1000BONKUSDT',
          'JUPUSDT', 'BIGTIMEUSDT', 'SSVUSDT', 'ETCUSDT')
# Symbols an exchange does not list are skipped on that exchange.
SYMBOLS = TOP30 + MORE30 + NEXT20
PRIORITY = {s: i for i, s in enumerate(SYMBOLS)}  # top 30 by market cap first, then by turnover


# Strategies run by the 4h machinery (stop, breakeven, exit on a closed 4h candle): trend and
# app/bot/donchian.py. Each has its own slots; both use the trend risk, margin and leverage settings.
# The 1h pool (since 8 Dec 2026) runs the same two rules on closed 1h candles with its own slots and is
# managed the same way (stop, +2% close, breakeven, exit on a closed 1h candle).
STRATEGY_1H = "trend_supertrend_1h"
HOUR_INTERVAL = "60"
HOUR_MS = 60 * 60_000
HOURLY_ENTRY_WINDOW_MS = 10 * 60_000  # 1h entries only within 10 minutes of the 1h close
FOUR_HOUR_STRATEGIES = (STRATEGY, "donchian_4h", STRATEGY_1H, "donchian_1h", "thrust_1h")  # thrust: app/bot/thrust.py


MARKET_SYMBOL = "BTCUSDT"
MARKET_KEY = "market"  # scan_trend's entry holding the market direction next to each strategy's readings


def market_direction(bars, period, stall_bars=0) -> dict | None:
    """Which side 4h entries may take: "Buy" while BTC's last closed 4h candle closes above its EMA
    of `period` candles, "Sell" otherwise. None when the filter is off or there are too few candles.
    With stall_bars, "stall" says whether BTC stopped moving its way: below the EMA, the last
    stall_bars candles made no lower low than the stall_bars before them; above it, no higher high."""
    closes = [b.close for b in bars]
    if period <= 0 or len(closes) < period:
        return None
    level = ema(closes, period)[-1]
    side = "Buy" if closes[-1] > level else "Sell"
    out = {"side": side, "close": closes[-1], "ema": level, "period": period, "candle_start": bars[-1].start}
    if stall_bars > 0 and len(bars) >= 2 * stall_bars:
        last, before = bars[-stall_bars:], bars[-2 * stall_bars:-stall_bars]
        out["stall"] = (min(b.low for b in last) > min(b.low for b in before) if side == "Sell"
                        else max(b.high for b in last) < max(b.high for b in before))
        out["stall_hours"] = stall_bars * 4
    return out


def is_trend(trade) -> bool:
    """True for every 4h-managed trade (trend or Donchian)."""
    return (getattr(trade, "signal", None) or {}).get("strategy") in FOUR_HOUR_STRATEGIES


def strategy_of(trade) -> str | None:
    return (getattr(trade, "signal", None) or {}).get("strategy")


def ema(values, period):
    out, k, value = [], 2 / (period + 1), None
    for i, v in enumerate(values):
        if i + 1 < period:
            out.append(None)
            continue
        value = sum(values[i + 1 - period:i + 1]) / period if value is None else value + k * (v - value)
        out.append(value)
    return out


def atr(highs, lows, closes, period=ATR_PERIOD):
    """Wilder ATR per bar (None until enough bars)."""
    trs = [highs[0] - lows[0]] + [max(h - l, abs(h - pc), abs(l - pc))
                                  for h, l, pc in zip(highs[1:], lows[1:], closes[:-1])]
    out, value = [], None
    for i, tr in enumerate(trs):
        if i + 1 < period:
            out.append(None)
            continue
        value = sum(trs[:period]) / period if value is None else (value * (period - 1) + tr) / period
        out.append(value)
    return out


def supertrend(highs, lows, closes, period=ST_PERIOD, mult=ST_MULT):
    """Direction per bar: 1 up, -1 down, None before ATR exists (TradingView ta.supertrend bands)."""
    a = atr(highs, lows, closes, period)
    direction, upper, lower, out = 1, None, None, []
    for i in range(len(closes)):
        if a[i] is None:
            out.append(None)
            continue
        mid = (highs[i] + lows[i]) / 2
        up, lo = mid + mult * a[i], mid - mult * a[i]
        prev_close = closes[i - 1] if i else closes[i]
        upper = up if upper is None or up < upper or prev_close > upper else upper
        lower = lo if lower is None or lo > lower or prev_close < lower else lower
        if direction == 1 and closes[i] < lower:
            direction = -1
        elif direction == -1 and closes[i] > upper:
            direction = 1
        out.append(direction)
    return out


@dataclass
class Reading:
    """Indicators on the last closed 4h candle."""
    start: int
    close: float
    direction: int
    previous_direction: int
    ema200: float
    atr: float

    @property
    def entry_side(self) -> str | None:
        if self.direction == self.previous_direction:
            return None
        if self.direction == 1 and self.close > self.ema200:
            return "Buy"
        if self.direction == -1 and self.close < self.ema200:
            return "Sell"
        return None

    def exit_due(self, side: str) -> bool:
        return self.direction == (-1 if side == "Buy" else 1)

    def to_dict(self) -> dict:
        return dict(candle_start=self.start, close=self.close, supertrend=self.direction,
                    previous_supertrend=self.previous_direction, ema200=round(self.ema200, 10),
                    atr=round(self.atr, 10))


def read(candles) -> Reading | None:
    """candles: closed 4h Candle objects (or rows) oldest first."""
    if len(candles) < MIN_BARS:
        return None
    rows = [(c.start, c.high, c.low, c.close) if hasattr(c, "start") else (int(c[0]), c[2], c[3], c[4])
            for c in candles]
    highs = [r[1] for r in rows]
    lows = [r[2] for r in rows]
    closes = [r[3] for r in rows]
    st = supertrend(highs, lows, closes)
    e = ema(closes, EMA_PERIOD)
    a = atr(highs, lows, closes)
    if None in (st[-1], st[-2], e[-1], a[-1]) or a[-1] <= 0:
        return None
    return Reading(rows[-1][0], closes[-1], st[-1], st[-2], e[-1], a[-1])


def plan(side: str, entry: float, atr_value: float, fee_rate: float) -> dict:
    """Stop, +1R trigger and breakeven level for an entry price."""
    from app.config import settings
    sign = 1 if side == "Buy" else -1
    risk = (settings.bot_trend_stop_atr or STOP_ATR) * atr_value
    return dict(stop=entry - sign * risk, unit_r=risk, one_r=entry + sign * risk,
                breakeven=entry * (1 + sign * (2 * fee_rate + BREAKEVEN_BUFFER)))


def locked_breakeven(state: dict, side: str, entry: float, percent: float) -> float:
    """The rest's protected level after a half close: `percent` in profit from the fill, never
    below the entry-plus-fees breakeven."""
    sign = 1 if side == "Buy" else -1
    level = (state.get("fill") or entry) * (1 + sign * percent / 100)
    return level if sign * (level - state["breakeven"]) > 0 else state["breakeven"]


def half_profit_due(state: dict, side: str, mark: float, percent: float) -> bool:
    """True once, when price first reaches +percent from the fill and half is not booked yet."""
    if percent <= 0 or state.get("half_done") or not mark or mark <= 0:
        return False
    sign = 1 if side == "Buy" else -1
    return sign * (mark - state["fill"] * (1 + sign * percent / 100)) >= 0


def profit_target_due(state: dict, side: str, entry: float, price: float, percent: float) -> bool:
    """True when price is at least +percent from the fill (the whole remaining position closes)."""
    if percent <= 0 or not price or price <= 0:
        return False
    sign = 1 if side == "Buy" else -1
    return sign * (price - (state.get("fill") or entry) * (1 + sign * percent / 100)) >= 0


def book_vwap(levels, qty: float) -> float | None:
    """Average price for closing `qty` against order-book levels [(price, size in coins), ...],
    best first. None when the visible book is too thin for the whole quantity or is invalid."""
    if not qty or qty <= 0:
        return None
    left, cost = qty, 0.
    try:
        for level in levels or []:
            price, size = float(level[0]), float(level[1])
            if not (math.isfinite(price) and math.isfinite(size) and price > 0 and size >= 0):
                return None
            take = min(left, size)
            cost += take * price
            left -= take
            if left <= qty * 1e-9:
                return cost / qty
    except (TypeError, ValueError, IndexError):
        return None
    return None


def rest_net_profit(side: str, entry: float, mark: float, size: float, qty: float, fee_rate: float,
                    entry_fee_total: float | None = None) -> float:
    """Net result of closing the remaining `size` at `mark`: its share of the entry fee, the exit
    fee at the taker rate, and a BREAKEVEN_BUFFER slippage allowance are all paid."""
    sign = 1 if side == "Buy" else -1
    entry_fee = (entry_fee_total if entry_fee_total is not None else fee_rate * entry * qty) * size / qty
    return sign * (mark - entry) * size - entry_fee - fee_rate * mark * size - BREAKEVEN_BUFFER * entry * size


def breakeven_step(state: dict, side: str, mark: float) -> tuple[dict, bool]:
    """Advance the worker-held breakeven. Returns (new state, close now)."""
    sign = 1 if side == "Buy" else -1
    if not mark or mark <= 0:
        return state, False
    if not state.get("armed"):
        if sign * (mark - state["one_r"]) >= 0:
            return {**state, "armed": True}, False
        return state, False
    return state, sign * (mark - state["breakeven"]) <= 0
