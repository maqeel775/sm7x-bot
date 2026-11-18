"""Fixed futures breakout timeframe comparisons; no orders or worker changes.

Run from backend: .venv/bin/python -m app.bot.timeframe_research
Uses the previous study's rules and executor; varies signal timeframe and
holding limit only. The cooldown remains 15 minutes to isolate these effects.
The hourly EMA50 filter remains fixed, including for four-hour entries.
"""
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

from app.bot.exit_research import DAY, MINUTE, SYMBOLS, FEE, load, replay
from app.bot.backtest import _get, atr_series, ema, resample

# Predefined before inspecting results: original 2h limit vs six entry bars.
CONFIGS = ((15, 120), (30, 120), (30, 180), (60, 120),
           (60, 360), (240, 120), (240, 1440))


def breakout_signals(rows, minutes):
    bars, hourly = resample(rows, minutes), resample(rows, 60)
    atr, trend = atr_series(bars), ema([b[4] for b in hourly], 50)
    signals, h = {}, -1
    for i in range(20, len(bars)):
        t = bars[i][0] + minutes*MINUTE
        while h+1 < len(hourly) and hourly[h+1][0]+60*MINUTE <= t:
            h += 1
        if h < 0 or trend[h] is None or atr[i] is None:
            continue
        close, channel = bars[i][4], bars[i-20:i]
        side = (1 if close > max(b[2] for b in channel) and hourly[h][4] > trend[h]
                else -1 if close < min(b[3] for b in channel) and hourly[h][4] < trend[h] else 0)
        if side:
            signals[t] = side, max(atr[i], close*.004)
    return signals


def main():
    end = int(datetime(2026, 11, 17, tzinfo=timezone.utc).timestamp()*1000)
    if end > int(_get('/v5/market/time', {})['timeSecond'])*1000:
        raise ValueError('Research end must be in the past')
    cache = Path('/tmp/sm7x-exit-research')
    cache.mkdir(parents=True, exist_ok=True)
    results = []
    # Two separate 28-day loads avoid the historical loader's 60,000-bar cap.
    for batch_end in (end-28*DAY, end):
        start = batch_end-28*DAY
        with ThreadPoolExecutor(max_workers=5) as pool:
            data = dict(zip(SYMBOLS, pool.map(lambda s: load(s, start, batch_end, cache, 7), SYMBOLS)))
        signals = {minutes: {s: breakout_signals(list(d['rows'].values()), minutes)
                            for s, d in data.items()} for minutes in (15, 30, 60, 240)}
        # Four independent fortnight windows in all, each starts and ends flat.
        for a in (start, start+14*DAY):
            b = a+14*DAY
            for minutes, hold in CONFIGS:
                series = {s: dict(d, breakout=signals[minutes][s]) for s, d in data.items()}
                for slip, intrabar in ((.0002, 'adverse'), (.0005, 'adverse'), (.0002, 'favorable')):
                    row = dict(start_utc=datetime.fromtimestamp(a/1000, timezone.utc).isoformat(),
                               end_utc=datetime.fromtimestamp(b/1000, timezone.utc).isoformat(),
                               entry_minutes=minutes, max_hold_minutes=hold,
                               slippage_per_leg=slip, intrabar=intrabar,
                               **replay(series, a, b, 'breakout_fixed_1.5R', slip, intrabar,
                                        max_hold_minutes=hold))
                    results.append(row)
                    print(json.dumps(row), flush=True)
    output = Path('../reports/timeframe-research.json')
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(dict(symbols=SYMBOLS, fee_per_leg=FEE,
                                      risk_usdt=2.5, notional_cap=1250,
                                      cooldown_minutes=15, warmup_days=7,
                                      results=results), indent=2)+'\n')


if __name__ == '__main__':
    main()
