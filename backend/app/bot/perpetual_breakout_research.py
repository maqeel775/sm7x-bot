"""Replay BTC, ETH and SOL USDT perpetual breakouts on public Bybit minute candles.

Run from backend with python -m app.bot.perpetual_breakout_research.
"""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from statistics import mean
from zoneinfo import ZoneInfo

from app.bot.backtest import MINUTE, _get, atr_series, history, resample

DAY = 1440 * MINUTE
SYMBOLS = ("BTCUSDT", "ETHUSDT", "SOLUSDT")
FEE, SLIP = .00055, .0002
NOTIONAL = 1250  # 250 USDT margin at 5x
ZONE = ZoneInfo("Asia/Karachi")


def load(symbol, start, end):
    rows = history(symbol, 1, start - DAY, end)
    if len(rows) != (end - start) // MINUTE + 1440:
        raise ValueError(f"Incomplete minute history for {symbol}")
    funding = _get("/v5/market/funding/history", dict(category="linear", symbol=symbol,
                   startTime=start, endTime=end - 1, limit=200))["list"]
    rates = {int(r["fundingRateTimestamp"]): float(r["fundingRate"]) for r in funding}
    if set(rates) != set(range(start, end, 8 * 60 * MINUTE)):
        raise ValueError(f"Check funding schedule or missing funding data for {symbol}")
    bars = resample(rows, 15)
    atr = atr_series(bars)
    signals = {}
    for i in range(20, len(bars)):
        close = bars[i][4]
        channel = bars[i - 20:i]
        side = 1 if close > max(r[2] for r in channel) else -1 if close < min(r[3] for r in channel) else 0
        if side:
            signals[bars[i][0] + 15 * MINUTE] = (side, atr[i])
    return {r[0]: r for r in rows}, signals, rates


def replay(start, end):
    with ThreadPoolExecutor(max_workers=3) as pool:
        data = dict(zip(SYMBOLS, pool.map(lambda s: load(s, start, end), SYMBOLS)))
    positions, pnl, days = {}, [], Counter()
    for t in range(start, end, MINUTE):
        for s, p in positions.items():
            rows, _, rates = data[s]
            # Approximate mark with the minute open at each actual settlement.
            p["funding"] -= p["side"] * p["qty"] * rows[t][1] * rates.get(t, 0)
        for s, (rows, signals, _) in data.items():
            if t not in signals or s in positions or len(positions) >= 2:
                continue
            side, atr = signals[t]
            entry = rows[t][1] * (1 + side * SLIP)
            positions[s] = dict(side=side, entry=entry, qty=NOTIONAL / entry,
                                stop=entry - side * atr, tp=entry + side * 2 * atr, funding=0.)
            days[datetime.fromtimestamp(t / 1000, ZONE).date()] += 1
        for s, p in list(positions.items()):
            _, o, h, l, c, _ = data[s][0][t]
            side, stop, tp = p["side"], p["stop"], p["tp"]
            if (side == 1 and l <= stop) or (side == -1 and h >= stop):
                exit_price = min(o, stop) if side == 1 else max(o, stop)
            elif (side == 1 and h >= tp) or (side == -1 and l <= tp):
                exit_price = tp
            elif t == end - MINUTE:
                exit_price = c
            else:
                continue
            exit_price *= 1 - side * SLIP
            pnl.append(p["qty"] * (side * (exit_price - p["entry"]) - FEE * (exit_price + p["entry"])) + p["funding"])
            del positions[s]
    first = datetime.fromtimestamp(start / 1000, ZONE).date().toordinal()
    last = datetime.fromtimestamp((end - 1) / 1000, ZONE).date().toordinal()
    daily = [days[date.fromordinal(i)] for i in range(first + 1, last)]
    print(date.fromordinal(first), "trades", len(pnl), "wins", sum(p > 0 for p in pnl),
          "net USDT", round(sum(pnl), 2), "entries/full day", round(mean(daily), 2),
          "days with six entries", sum(n >= 6 for n in daily), "/", len(daily))


if __name__ == "__main__":
    for end_date in ("2026-10-17", "2026-11-17"):
        end = int(datetime.fromisoformat(end_date).replace(tzinfo=timezone.utc).timestamp() * 1000)
        replay(end - 28 * DAY, end)
