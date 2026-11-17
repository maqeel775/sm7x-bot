"""Historical BTC spot/perpetual carry experiment. No account or order access."""
from datetime import date, timedelta
from app.bot.backtest import _get
from app.bot.weekly_research import EPOCH, DAY_MS, START, SPLIT, spot_history

END = date(2026, 11, 1)
SYMBOL = "BTCUSDT"


def download(path, params, timestamp):
    start = (START - EPOCH).days * DAY_MS
    end = (END - EPOCH).days * DAY_MS - 1
    result = {}
    end_key = "endTime" if timestamp else "end"
    while end >= start:
        rows = _get(path, {**params, end_key: end, "symbol": SYMBOL, "category": "linear"})["list"]
        if not rows:
            raise ValueError("Incomplete data from Bybit")
        batch = {int(r[timestamp] if timestamp else r[0]): r for r in rows}
        if min(batch) > end:
            raise ValueError("Pagination did not advance")
        result.update({k: v for k, v in batch.items() if start <= k <= end})
        end = min(batch) - 1
    return result


def run():
    spot = spot_history(SYMBOL, START, END)
    perp = download("/v5/market/kline", {"interval": "D", "limit": 1000}, None)
    mark = download("/v5/market/mark-price-kline", {"interval": "240", "limit": 1000}, None)
    funding = download("/v5/market/funding/history", {"limit": 200}, "fundingRateTimestamp")
    # BTC settled every eight hours in this sample. Fail instead of filling missing history.
    t0, t1 = ((d - EPOCH).days * DAY_MS for d in (START, END))
    assert set(funding) == set(range(t0, t1, DAY_MS // 3))
    assert set(mark) == set(range(t0, t1, DAY_MS // 6))
    for interval in (1, 3):
        print("Reopen every", interval, "month(s)")
        simulate(spot, perp, mark, funding, interval)


def simulate(spot, perp, mark, funding, interval):
    months = []
    day = START
    while day < END:
        t = (day - EPOCH).days * DAY_MS
        opening_day = day.day == 1 and (day.month - 1) % interval == 0
        if opening_day:
            spot_in, perp_in = spot[day][0], float(perp[t][1])
            qty = 250 / spot_in
            earned = 0
            max_adverse = 0
        for hour in (0, 8, 16):
            ts = t + hour * 3600000
            if not opening_day or hour:
                earned += qty * float(mark[ts][1]) * float(funding[ts]["fundingRate"])
        max_adverse = max(max_adverse, qty * (float(perp[t][2]) - perp_in))
        tomorrow = day + timedelta(days=1)
        if tomorrow == END or (tomorrow.day == 1 and (tomorrow.month - 1) % interval == 0):
            spot_out, perp_out = spot[day][1], float(perp[t][4])
            # Combined fee and adverse fill allowance on each leg, both directions.
            cost = qty * ((spot_in + spot_out) * .0012 + (perp_in + perp_out) * .00075)
            pnl = earned + qty * (spot_out - spot_in + perp_in - perp_out) - cost
            months.append((day, pnl, max_adverse))
        day += timedelta(days=1)
    for a, b in [(START, SPLIT), (SPLIT, END)]:
        data = [r for r in months if a <= r[0] < b]
        print(a, b, "periods", len(data), "positive", sum(r[1] > 0 for r in data),
              "net", round(sum(r[1] for r in data), 2), "worst period", round(min(r[1] for r in data), 2),
              "max adverse short PnL", round(max(r[2] for r in data), 2))


if __name__ == "__main__":
    run()
