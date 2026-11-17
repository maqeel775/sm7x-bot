"""Research only. Run from backend with python -m app.bot.weekly_research."""
from datetime import date, timedelta

from app.bot.backtest import _get

START = date(2022, 1, 1)
SPLIT = date(2025, 1, 1)
END = date(2026, 11, 17)  # exclusive, UTC
EPOCH = date(1970, 1, 1)
DAY_MS = 86_400_000
BALANCE = 5000
ALLOCATION = 250  # starting spot capital per coin, with gains and losses reinvested


def spot_history(symbol, start, end):
    cursor = (end - EPOCH).days * DAY_MS - 1
    candles = {}
    while cursor >= (start - EPOCH).days * DAY_MS:
        rows = _get("/v5/market/kline", dict(category="spot", symbol=symbol, interval="D",
                                            end=cursor, limit=1000))["list"]
        if not rows:
            break
        for row in rows:
            day = EPOCH + timedelta(days=int(row[0]) // DAY_MS)
            if start <= day < end:
                candles[day] = (float(row[1]), float(row[4]))
        oldest = min(int(row[0]) for row in rows)
        if oldest > cursor:
            raise RuntimeError("Bybit candle pagination stopped advancing")
        cursor = oldest - 1
    if len(candles) != (end - start).days:
        raise RuntimeError(f"Incomplete daily candles for {symbol}")
    return candles


def replay(history, start, end, hold=False, fee=0.001, slip=0.0002):
    cash = {s: ALLOCATION for s in history}
    units = dict.fromkeys(history, 0.0)
    cost = dict.fromkeys(history, 0.0)
    peak = BALANCE
    drawdown = 0.0
    profits = []
    for offset in range((end - start).days):
        day = start + timedelta(days=offset)
        equity = BALANCE - len(history) * ALLOCATION
        for s, bars in history.items():
            opening, close = bars[day]
            if hold or day.weekday() == 0:
                # Saturday's completed seven-day return is known before Monday's open.
                long = hold or bars[day - timedelta(days=2)][1] > bars[day - timedelta(days=9)][1]
                if long and not units[s]:
                    cost[s] = cash[s]
                    units[s] = cash[s] / (opening * (1 + slip) * (1 + fee))
                    cash[s] = 0
                elif not long and units[s]:
                    cash[s] = units[s] * opening * (1 - slip) * (1 - fee)
                    profits.append(cash[s] - cost[s])
                    units[s] = 0
            if day == end - timedelta(days=1) and units[s]:
                cash[s] = units[s] * close * (1 - slip) * (1 - fee)
                profits.append(cash[s] - cost[s])
                units[s] = 0
            equity += cash[s] + units[s] * close
        peak = max(peak, equity)
        drawdown = max(drawdown, 1 - equity / peak)
    return dict(net_usdt=round(equity - BALANCE, 2), trades=len(profits),
                wins=sum(p > 0 for p in profits), close_drawdown_pct=round(100 * drawdown, 2))


if __name__ == "__main__":
    data = {s: spot_history(s, START - timedelta(days=9), END) for s in ("BTCUSDT", "ETHUSDT")}
    for a, b in [(START, SPLIT), (SPLIT, END)]:
        print(a, b, "weekly", replay(data, a, b), "buy_hold", replay(data, a, b, hold=True))
