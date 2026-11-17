"""Backtest: replay real Bybit price history to compare strategies before the bot uses them.

Uses Bybit's public main-site market data (read only, no key, no trading), even
when the bot itself runs on testnet, because testnet prices are thin and unreal.

The simulation applies the bot's own rules: at most BOT_MAX_POSITIONS open, one
per pair, BOT_MARGIN_PERCENT margin at BOT_LEVERAGE, take-profit and stop with
their minimum distances, the trailing stop, the time limit, and a taker fee on
entry and exit. When a candle touches both the stop and the take-profit, the stop
is assumed to come first (the cautious reading).
"""

import json
import math
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from dataclasses import asdict, field

from app.bot.indicators import ema
from app.bot.strategy import Candle, Rules, exits, trend_pullback, net_profit_price, stop_loss_cost
from app.config import settings
from app.exchanges.bybit import is_crypto

MAINNET = "https://api.bybit.com"
MINUTE = 60_000


# ---- data -----------------------------------------------------------------------

def _get(path: str, params: dict) -> dict:
    url = f"{MAINNET}{path}?{urllib.parse.urlencode(params)}"
    request = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "SM7X-backtest/0.1"})
    last_error = None
    for attempt in range(3):
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                data = json.loads(response.read())
            if int(data.get("retCode", -1)) != 0:
                raise RuntimeError(f"Bybit: {data.get('retMsg')}")
            return data.get("result") or {}
        except (OSError, ValueError, RuntimeError) as error:
            last_error = error
            time.sleep(0.5 * (attempt + 1))
    raise RuntimeError(f"Could not load Bybit market data ({last_error}).")


def top_pairs(count: int) -> list[tuple[str, float]]:
    """(symbol, 24h turnover) for the most traded USDT perpetuals on the main site."""
    live = set()
    cursor = ""
    for _ in range(5):
        params = {"category": "linear", "limit": 1000}
        if cursor:
            params["cursor"] = cursor
        result = _get("/v5/market/instruments-info", params)
        for row in result.get("list") or []:
            if (row.get("status") == "Trading" and row.get("contractType") == "LinearPerpetual"
                    and row.get("quoteCoin") == "USDT" and is_crypto(row)):
                live.add(row["symbol"])
        cursor = result.get("nextPageCursor") or ""
        if not cursor:
            break
    tickers = _get("/v5/market/tickers", {"category": "linear"}).get("list") or []
    rows = [(t["symbol"], float(t.get("turnover24h") or 0)) for t in tickers if t.get("symbol") in live]
    rows.sort(key=lambda row: row[1], reverse=True)
    return rows[:count]


def history(symbol: str, interval_minutes: int, start_ms: int, end_ms: int) -> list[tuple]:
    """Closed candles (start, open, high, low, close, volume), oldest first."""
    length = interval_minutes * MINUTE
    rows: dict[int, tuple] = {}
    end = end_ms
    for _ in range(60):
        batch = _get("/v5/market/kline", {"category": "linear", "symbol": symbol, "interval": str(interval_minutes),
                                          "end": end, "limit": 1000}).get("list") or []
        if not batch:
            break
        for r in batch:
            start = int(r[0])
            if start_ms <= start and start + length <= end_ms:
                rows[start] = (start, float(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[5]))
        oldest = int(batch[-1][0])
        if oldest <= start_ms or len(batch) < 1000:
            break
        end = oldest - 1
    return [rows[k] for k in sorted(rows)]


def resample(candles: list[tuple], minutes: int) -> list[tuple]:
    """Join 1-minute candles into complete N-minute candles."""
    length = minutes * MINUTE
    groups: dict[int, list[tuple]] = {}
    for c in candles:
        groups.setdefault(c[0] // length * length, []).append(c)
    out = []
    for start in sorted(groups):
        g = groups[start]
        if len(g) == minutes:
            out.append((start, g[0][1], max(x[2] for x in g), min(x[3] for x in g), g[-1][4], sum(x[5] for x in g)))
    return out


# ---- indicator series (whole history at once) -------------------------------------

def rsi_series(closes: list[float], period: int = 14) -> list[float | None]:
    out: list[float | None] = [None] * len(closes)
    if len(closes) <= period:
        return out
    gains = sum(max(closes[i] - closes[i - 1], 0) for i in range(1, period + 1))
    losses = sum(max(closes[i - 1] - closes[i], 0) for i in range(1, period + 1))
    avg_gain, avg_loss = gains / period, losses / period

    def value() -> float:
        if avg_loss == 0:
            return 100.0 if avg_gain > 0 else 50.0
        return 100 - 100 / (1 + avg_gain / avg_loss)

    out[period] = value()
    for i in range(period + 1, len(closes)):
        change = closes[i] - closes[i - 1]
        avg_gain = (avg_gain * (period - 1) + max(change, 0)) / period
        avg_loss = (avg_loss * (period - 1) + max(-change, 0)) / period
        out[i] = value()
    return out


def atr_series(candles: list[tuple], period: int = 14) -> list[float | None]:
    out: list[float | None] = [None] * len(candles)
    if len(candles) <= period:
        return out
    ranges = [0.0] + [max(candles[i][2] - candles[i][3], abs(candles[i][2] - candles[i - 1][4]), abs(candles[i][3] - candles[i - 1][4]))
                      for i in range(1, len(candles))]
    value = sum(ranges[1:period + 1]) / period
    out[period] = value
    for i in range(period + 1, len(candles)):
        value = (value * (period - 1) + ranges[i]) / period
        out[i] = value
    return out


def rolling(values: list[float], period: int) -> tuple[list[float | None], list[float | None]]:
    """Rolling mean and standard deviation, aligned (None until enough data)."""
    means: list[float | None] = [None] * len(values)
    stds: list[float | None] = [None] * len(values)
    for i in range(period - 1, len(values)):
        window = values[i - period + 1 : i + 1]
        mean = sum(window) / period
        means[i] = mean
        stds[i] = math.sqrt(sum((v - mean) ** 2 for v in window) / period)
    return means, stds


# ---- variant settings ----------------------------------------------------------------

@dataclass
class Variant:
    """One strategy setup to test. Defaults are the bot's current settings."""
    strategy: str = "trend_cross"
    trailing_profit: bool = field(default_factory=lambda: settings.bot_trailing_profit)
    net_take_profit_percent: float = field(default_factory=lambda: settings.bot_net_take_profit_percent)
    exit_cost_buffer_percent: float = field(default_factory=lambda: settings.bot_exit_cost_buffer_percent)
    trailing_lock_percent: float = field(default_factory=lambda: settings.bot_trailing_lock_percent)
    taker_fee_percent: float = 0.055
    candle_minutes: int = 5
    take_profit_atr: float = field(default_factory=lambda: settings.bot_take_profit_atr)
    stop_loss_atr: float = field(default_factory=lambda: settings.bot_stop_loss_atr)
    min_take_profit_percent: float = field(default_factory=lambda: settings.bot_min_take_profit_percent)
    min_stop_loss_percent: float = field(default_factory=lambda: settings.bot_min_stop_loss_percent)
    trailing_activate_percent: float = field(default_factory=lambda: settings.bot_trailing_activate_percent)
    trailing_distance_percent: float = field(default_factory=lambda: settings.bot_trailing_distance_percent)
    max_positions: int = field(default_factory=lambda: settings.bot_max_positions)
    margin_percent: float = field(default_factory=lambda: settings.bot_margin_percent)
    risk_percent: float = field(default_factory=lambda: settings.bot_risk_percent)
    risk_slippage_percent: float = field(default_factory=lambda: settings.bot_risk_slippage_percent)
    leverage: int = field(default_factory=lambda: settings.bot_leverage)
    max_hold_minutes: int = field(default_factory=lambda: settings.bot_max_hold_minutes)


# ---- strategies -----------------------------------------------------------------------
# Each returns entries: (candle index, side, take_profit, stop_loss)

def variant_exits(side, entry, atr_value, v):
    tp, sl = exits(side, entry, atr_value, v.take_profit_atr, v.stop_loss_atr,
                   v.min_take_profit_percent, v.min_stop_loss_percent)
    tp = net_profit_price(side, entry, v.taker_fee_percent / 100,
                          v.net_take_profit_percent, v.exit_cost_buffer_percent)
    return tp, sl


def trend_cross_entries(candles: list[tuple], hourly: list[tuple], minutes: int, v: Variant) -> list[tuple]:
    """The current live rule (see strategy.py), applied to every closed candle."""
    r = Rules()
    closes = [c[4] for c in candles]
    fast, slow = ema(closes, r.fast_period), ema(closes, r.slow_period)
    strength, move = rsi_series(closes, r.rsi_period), atr_series(candles, r.atr_period)
    volumes = [c[5] for c in candles]
    hourly_ema = ema([h[4] for h in hourly], r.trend_period)
    entries, h = [], -1
    for i in range(max(r.slow_period + 1, r.volume_period + 1), len(candles)):
        close_time = candles[i][0] + minutes * MINUTE
        while h + 1 < len(hourly) and hourly[h + 1][0] + 60 * MINUTE <= close_time:
            h += 1
        if h < 0 or hourly_ema[h] is None or None in (fast[i], fast[i - 1], slow[i], slow[i - 1], strength[i], move[i]):
            continue
        if volumes[i] <= sum(volumes[i - r.volume_period : i]) / r.volume_period:
            continue
        up, down = hourly[h][4] > hourly_ema[h], hourly[h][4] < hourly_ema[h]
        side = None
        if up and fast[i - 1] <= slow[i - 1] and fast[i] > slow[i] and r.rsi_long_min <= strength[i] <= r.rsi_long_max:
            side = "Buy"
        elif down and fast[i - 1] >= slow[i - 1] and fast[i] < slow[i] and r.rsi_short_min <= strength[i] <= r.rsi_short_max:
            side = "Sell"
        if side:
            tp, sl = variant_exits(side, closes[i], move[i], v)
            entries.append((i, side, tp, sl))
    return entries


def mean_reversion_entries(candles: list[tuple], hourly: list[tuple], minutes: int, v: Variant,
                           band_period: int = 20, band_width: float = 2.0, min_tp_percent: float = 0.3) -> list[tuple]:
    """Fade stretched moves: close outside the Bollinger Band with RSI extreme; target the middle band."""
    closes = [c[4] for c in candles]
    mid, std = rolling(closes, band_period)
    strength, move = rsi_series(closes, 14), atr_series(candles, 14)
    entries = []
    for i in range(band_period, len(candles)):
        if None in (mid[i], std[i], strength[i], move[i]) or std[i] == 0:
            continue
        price, lower, upper = closes[i], mid[i] - band_width * std[i], mid[i] + band_width * std[i]
        side = None
        if price < lower and strength[i] < 30:
            side = "Buy"
        elif price > upper and strength[i] > 70:
            side = "Sell"
        if not side:
            continue
        tp = mid[i]
        if abs(tp - price) / price * 100 < min_tp_percent:
            continue  # target too close to beat the fees
        loss = max(v.stop_loss_atr * 1.5 * move[i], price * v.min_stop_loss_percent / 100)
        sl = price - loss if side == "Buy" else price + loss
        entries.append((i, side, tp, sl))
    return entries


def trend_pullback_entries(candles: list[tuple], hourly: list[tuple], minutes: int, v: Variant) -> list[tuple]:
    bars = [Candle(*row) for row in candles]
    hours = [Candle(*row) for row in hourly]
    entries = []
    h = 0
    for i, bar in enumerate(bars):
        end = bar.start + minutes * MINUTE
        while h < len(hours) and hours[h].start + 60 * MINUTE <= end:
            h += 1
        signal = trend_pullback("", bars[max(0, i - 79):i + 1], hours[max(0, h - 80):h])
        if signal:
            tp, sl = variant_exits(signal.side, signal.price, signal.atr, v)
            entries.append((i, signal.side, tp, sl))
    return entries


STRATEGIES = {
    "trend_pullback": ("Hourly trend + rejected breakout", trend_pullback_entries),
    "trend_cross": ("Trend + EMA cross (current)", trend_cross_entries),
    "mean_reversion": ("Mean reversion (Bollinger + RSI)", mean_reversion_entries),
}


# ---- simulation ---------------------------------------------------------------------

@dataclass
class Position:
    symbol: str
    side: str
    entry: float
    tp: float
    sl: float
    opened: int  # ms
    active: bool = False
    best: float = 0.0
    trail_stop: float | None = None
    qty: float = 0.0


def simulate(series: dict[str, list[tuple]], entries: dict[str, list[tuple]], ranks: dict[str, int],
             minutes: int, balance: float, fee_percent: float, v: Variant | None = None) -> dict:
    """Walk all pairs candle by candle with the bot's position rules. Returns stats and trades."""
    v = v or Variant(candle_minutes=minutes)
    length = minutes * MINUTE
    by_time: dict[int, list[tuple]] = {}
    for symbol, rows in entries.items():
        for i, side, tp, sl in rows:
            candle = series[symbol][i]
            by_time.setdefault(candle[0] + length, []).append((ranks.get(symbol, 999), symbol, side, candle[4], tp, sl))
    index = {symbol: {c[0]: c for c in rows} for symbol, rows in series.items()}
    times = sorted({c[0] for rows in series.values() for c in rows})
    fee = fee_percent / 100
    hold_ms = v.max_hold_minutes * MINUTE
    act_pct, dist_pct = v.trailing_activate_percent / 100, v.trailing_distance_percent / 100

    open_positions: list[Position] = []
    trades = []

    def close(p: Position, price: float, when: int, reason: str):
        pnl = p.qty * ((price - p.entry) * (1 if p.side == "Buy" else -1) - fee * (p.entry + price))
        trades.append({"symbol": p.symbol, "side": p.side, "entry": p.entry, "exit": price, "pnl": pnl,
                       "reason": reason, "qty": p.qty, "opened": p.opened, "closed": when, "minutes": (when - p.opened) // MINUTE})
        open_positions.remove(p)

    marks = {}
    for start in times:
        marks.update({symbol: index[symbol][start][4] for symbol in index if start in index[symbol]})
        close_time = start + length
        # 1. manage open positions with this candle
        for p in list(open_positions):
            c = index[p.symbol].get(start)
            if c is None or start + length <= p.opened:
                continue
            _, o, high, low, last, _ = c
            long = p.side == "Buy"
            stop = p.sl
            if p.trail_stop is not None:
                stop = max(stop, p.trail_stop) if long else min(stop, p.trail_stop)
            if (long and low <= stop) or (not long and high >= stop):
                price = min(o, stop) if long else max(o, stop)
                close(p, price, close_time, "trailing_stop" if p.trail_stop is not None and stop == p.trail_stop else "stop_loss")
                continue
            if not (v.trailing_profit and dist_pct > 0) and ((long and high >= p.tp) or (not long and low <= p.tp)):
                close(p, max(o, p.tp) if long else min(o, p.tp), close_time, "take_profit")
                continue
            if dist_pct > 0:
                lock = net_profit_price(p.side, p.entry, fee, v.trailing_lock_percent, v.exit_cost_buffer_percent)
                distance = p.entry * dist_pct
                activate = max(lock + distance, p.entry * (1 + act_pct)) if long else min(lock - distance, p.entry * (1 - act_pct))
                if not p.active and ((long and high >= activate) or (not long and low <= activate)):
                    p.active, p.best = True, (high if long else low)
                if p.active:
                    p.best = max(p.best, high) if long else min(p.best, low)
                    p.trail_stop = p.best - distance if long else p.best + distance
            if hold_ms and close_time - p.opened >= hold_ms:
                close(p, last, close_time, "time_limit")
        # 2. new signals on the candle that just closed
        for _, symbol, side, price, tp, sl in sorted(by_time.get(close_time, [])):
            if len(open_positions) >= v.max_positions:
                break
            if any(p.symbol == symbol for p in open_positions):
                continue
            equity = balance + sum(t["pnl"] for t in trades) + sum(
                p.qty * ((marks[p.symbol] - p.entry) * (1 if p.side == "Buy" else -1) - p.entry * fee)
                for p in open_positions)
            if equity <= 0:
                continue
            margin = equity * v.margin_percent / 100
            qty = margin / (1 / v.leverage + fee) / price
            if v.risk_percent > 0:
                unit_risk = stop_loss_cost(price, sl, fee, v.risk_slippage_percent)
                qty = min(qty, equity * v.risk_percent / 100 / unit_risk)
            open_positions.append(Position(symbol, side, price, tp, sl, close_time, qty=qty))
    for p in list(open_positions):  # still open at the end: close at the last price
        last = series[p.symbol][-1]
        close(p, last[4], last[0] + length, "end_of_test")
    return summarize(trades, times, length, balance)


def summarize(trades: list[dict], times: list[int], length: int, balance: float) -> dict:
    wins = [t["pnl"] for t in trades if t["pnl"] > 0]
    losses = [t["pnl"] for t in trades if t["pnl"] <= 0]
    equity, peak, drawdown = 0.0, 0.0, 0.0
    for t in sorted(trades, key=lambda t: t["closed"]):
        equity += t["pnl"]
        peak = max(peak, equity)
        drawdown = max(drawdown, peak - equity)
    days = max(1e-9, (times[-1] + length - times[0]) / 86_400_000) if times else 1
    reasons: dict[str, int] = {}
    for t in trades:
        reasons[t["reason"]] = reasons.get(t["reason"], 0) + 1
    net = sum(t["pnl"] for t in trades)
    return {
        "trades": len(trades),
        "trades_per_day": round(len(trades) / days, 1),
        "win_rate": round(len(wins) / len(trades) * 100, 1) if trades else 0.0,
        "net_pnl": round(net, 2),
        "net_percent": round(net / balance * 100, 2),
        "avg_win": round(sum(wins) / len(wins), 2) if wins else 0.0,
        "avg_loss": round(sum(losses) / len(losses), 2) if losses else 0.0,
        "profit_factor": round(sum(wins) / -sum(losses), 2) if losses and sum(losses) < 0 else None,
        "max_drawdown": round(drawdown, 2),
        "exits": reasons,
    }


def run(days: int = 7, pairs: int = 20, balance: float = 5000.0, fee_percent: float = 0.055,
        variants: list[dict] | None = None, base_minutes: int = 1) -> dict:
    """Load history once (base_minutes candles) and test each variant.

    Variants with candle_minutes not a multiple of base_minutes are skipped.
    """
    chosen = [Variant(**raw) for raw in (variants or [
        {"strategy": "trend_cross", "candle_minutes": 1}, {"strategy": "trend_cross", "candle_minutes": 5},
        {"strategy": "trend_pullback", "candle_minutes": 5},
        {"strategy": "mean_reversion", "candle_minutes": 1}, {"strategy": "mean_reversion", "candle_minutes": 5},
    ])]
    end = int(time.time() * 1000) // MINUTE * MINUTE
    start = end - days * 86_400_000
    warm = start - 300 * max(v.candle_minutes for v in chosen) * MINUTE  # history to settle the indicators
    universe = top_pairs(pairs)
    ranks = {symbol: n for n, (symbol, _) in enumerate(universe)}

    def load(symbol: str):
        try:
            return symbol, history(symbol, base_minutes, warm, end), history(symbol, 60, warm - 60 * 60 * MINUTE, end)
        except RuntimeError:
            return symbol, [], []

    with ThreadPoolExecutor(max_workers=6) as pool:
        loaded = [row for row in pool.map(load, [s for s, _ in universe]) if row[1]]

    results = []
    for v in chosen:
        v.taker_fee_percent = fee_percent
        if v.candle_minutes % base_minutes or v.strategy not in STRATEGIES:
            continue
        label, finder = STRATEGIES[v.strategy]
        series, entries = {}, {}
        for symbol, base, hourly in loaded:
            candles = base if v.candle_minutes == base_minutes else resample_from(base, base_minutes, v.candle_minutes)
            found = finder(candles, hourly, v.candle_minutes, v)
            series[symbol] = [c for c in base if c[0] >= start]
            # Enter at the signal close, then check exits at the finest resolution loaded.
            base_index = {c[0]: j for j, c in enumerate(series[symbol])}
            entries[symbol] = []
            for i, side, tp, sl in found:
                if candles[i][0] < start:
                    continue
                last_base = candles[i][0] + (v.candle_minutes - base_minutes) * MINUTE
                j = base_index.get(last_base)
                if j is not None and j + 1 < len(series[symbol]):
                    entries[symbol].append((j, side, tp, sl))
        stats = simulate(series, entries, ranks, base_minutes, balance, fee_percent, v)
        results.append({"label": label, "settings": asdict(v), "strategy": v.strategy,
                        "candle_minutes": v.candle_minutes, **stats})
    return {"days": days, "pairs": [s for s, *_ in loaded], "balance": balance, "fee_percent": fee_percent,
            "results": results}


def resample_from(candles: list[tuple], base_minutes: int, minutes: int) -> list[tuple]:
    """Join base_minutes candles into complete N-minute candles."""
    length, per = minutes * MINUTE, minutes // base_minutes
    groups: dict[int, list[tuple]] = {}
    for c in candles:
        groups.setdefault(c[0] // length * length, []).append(c)
    return [(k, g[0][1], max(x[2] for x in g), min(x[3] for x in g), g[-1][4], sum(x[5] for x in g))
            for k, g in sorted(groups.items()) if len(g) == per]
