"""Test one entry change on the same five markets and periods as the room study."""
import json
from pathlib import Path

from app.bot.backtest import resample
from app.bot.entry_research import features, passes
from app.bot.exit_research import DAY, MINUTE, replay
from app.bot.improve_research import FIVE, PERIODS, batch, totals
from app.bot.indicators import ema
from app.bot.risk_reward_research import attach_signals


def reclaim_signals(data):
    rows = list(data['rows'].values())
    bars = resample(rows, 3)
    hours = resample(rows, 60)
    closes = [r[4] for r in bars]
    fast, slow = ema(closes, 9), ema(closes, 21)
    hourly = ema([r[4] for r in hours], 50)
    signals = {}
    h = -1
    for i, bar in enumerate(bars):
        t = bar[0] + 3*MINUTE
        while h+1 < len(hours) and hours[h+1][0]+60*MINUTE <= t:
            h += 1
        if i < 21 or h < 50:
            continue
        side = 0
        if hours[h][4] > hourly[h] and fast[i] > slow[i] and closes[i-1] <= fast[i-1] and closes[i] > fast[i]:
            side = 1
        elif hours[h][4] < hourly[h] and fast[i] < slow[i] and closes[i-1] >= fast[i-1] and closes[i] < fast[i]:
            side = -1
        if side:
            signals[t] = side, 0  # attach_signals calculates the structural stop and ATR
    return signals


def main():
    results = []
    for label, end in PERIODS:
        for batch_end in (int(end.timestamp()*1000)-28*DAY, int(end.timestamp()*1000)):
            start = batch_end-28*DAY
            data = batch(FIVE, start, batch_end)
            if set(data) != set(FIVE):
                raise RuntimeError('Incomplete symbol history')
            for s, d in data.items():
                filters = features(list(d['rows'].values()))
                signals = attach_signals(s, dict(d, cross=reclaim_signals(d)))['risk_reward']
                d['risk_reward'] = {t:v for t,v in signals.items() if passes('confirm_15m',v[0],filters.get(t))}
            for a in (start,start+14*DAY):
                for slip in (.0002,.0005):
                    result = replay(data,a,a+14*DAY,'cross_risk_reward_v1',slip,stop_min_percent=1.2,
                                    limit_wait_minutes=3,entry_fee=.0002,max_positions=4)
                    results.append(dict(period=label,start_ms=a,candidate='reclaim',slippage_per_leg=slip,**result))
    summary = {f'{p}@{slip}': totals(results,p,'reclaim',slip) for p in ('A','B','C','ABC') for slip in (.0002,.0005)}
    Path('../reports/reclaim-research.json').write_text(json.dumps(dict(summary=summary,results=results),indent=2)+'\n')
    print(summary)


if __name__ == '__main__':
    main()
