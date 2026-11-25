"""Public indicator comparison using SM7X exits. Run from backend."""
import json
from pathlib import Path
from math import sqrt

from app.bot.backtest import atr_series, resample
from app.bot.exit_research import DAY, MINUTE, replay
from app.bot.improve_research import FIVE, PERIODS, batch, totals
from app.bot.risk_reward_research import attach_signals


def supertrend(rows):
    bars = resample(rows, 15)
    upper = lower = None
    side = -1
    signals = {}
    for i, (bar, atr) in enumerate(zip(bars, atr_series(bars, 10))):
        if atr is None:
            continue
        mid = (bar[2] + bar[3]) / 2
        hi, lo = mid + 3 * atr, mid - 3 * atr
        prev_close = bars[i-1][4]
        upper = hi if upper is None or prev_close > upper else min(hi, upper)
        lower = lo if lower is None or prev_close < lower else max(lo, lower)
        previous = side
        if side == -1 and bar[4] > upper:
            side = 1
        elif side == 1 and bar[4] < lower:
            side = -1
        if previous != side:
            signals[bar[0] + 15 * MINUTE] = side, 0
    return signals


def bollinger(rows):
    bars = resample(rows, 3)
    closes = [bar[4] for bar in bars]
    signals = {}
    previous = 0
    for i in range(99, len(bars)):
        window = closes[i-99:i+1]
        mean = sum(window)/100
        width = 2 * sqrt(sum((x-mean)**2 for x in window)/100)
        side = 1 if closes[i] < mean-width else -1 if closes[i] > mean+width else 0
        if side and side != previous:
            signals[bars[i][0] + 3*MINUTE] = side, 0
        previous = side
    return signals


def main():
    results = []
    for label, end in PERIODS:
        for stop in (int(end.timestamp()*1000)-28*DAY, int(end.timestamp()*1000)):
            start = stop - 28*DAY
            raw = batch(FIVE, start, stop)
            if set(raw) != set(FIVE):
                raise ValueError('Incomplete history')
            for make in (supertrend, bollinger):
                data = {s:attach_signals(s, dict(d, cross=make(list(d['rows'].values())))) for s,d in raw.items()}
                for a in (start, start+14*DAY):
                    for slip in (.0002,.0005):
                        result = replay(data,a,a+14*DAY,'cross_risk_reward_v1',slip,stop_min_percent=1.2,
                                        limit_wait_minutes=3,entry_fee=.0002,max_positions=4)
                        results.append(dict(period=label,start_ms=a,candidate=make.__name__,slippage_per_leg=slip,**result))
    summary = {f'{p}@{slip}': {name:totals(results,p,name,slip) for name in ('supertrend','bollinger')}
               for p in ('A','B','C','ABC') for slip in (.0002,.0005)}
    Path('../reports/public-signal-research.json').write_text(json.dumps(dict(symbols=FIVE,summary=summary,results=results),indent=2)+'\n')

if __name__ == '__main__':
    main()
