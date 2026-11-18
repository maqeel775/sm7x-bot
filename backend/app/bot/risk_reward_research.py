"""Replay the exact new exit planner, with existing cross entries and structure."""
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

from app.bot.exit_research import DAY, MINUTE, SYMBOLS, load, replay
from app.bot.backtest import atr_series, resample
from app.bot.strategy import Candle, Signal
from app.bot.risk_exits import with_structure


def attach_signals(symbol, data):
    rows = list(data['rows'].values())
    bars, hours = resample(rows, 3), resample(rows, 60)
    atr = atr_series(bars)
    index = {b[0]+3*MINUTE: i for i, b in enumerate(bars)}
    h, out = -1, {}
    for t, (side, _) in sorted(data['cross'].items()):
        i = index[t]
        while h+1 < len(hours) and hours[h+1][0]+60*MINUTE <= t:
            h += 1
        signal = Signal(symbol, 'Buy' if side == 1 else 'Sell', bars[i][4], atr[i], 50, 0, 0, bars[i][0])
        signal = with_structure(signal, [Candle(*b) for b in bars[max(0,i-4):i+1]],
                                [Candle(*b) for b in hours[max(0,h-19):h+1]])
        if signal.structure_stop is not None and signal.target_limit is not None:
            out[t] = side, signal.atr, signal.structure_stop, signal.target_limit
    return dict(data, risk_reward=out)


def main():
    end = int(datetime(2026, 11, 17, tzinfo=timezone.utc).timestamp()*1000)
    cache = Path('/tmp/sm7x-exit-research')
    cache.mkdir(parents=True, exist_ok=True)
    results = []
    for batch_end in (end-28*DAY, end):
        start = batch_end-28*DAY
        with ThreadPoolExecutor(max_workers=5) as pool:
            raw = dict(zip(SYMBOLS, pool.map(lambda s: load(s, start, batch_end, cache, 7), SYMBOLS)))
        data = {s: attach_signals(s, d) for s, d in raw.items()}
        for a in (start, start+14*DAY):
            for candidate in ('cross_tight_trail', 'cross_risk_reward_v1'):
                for slip, intrabar in ((.0002, 'adverse'), (.0005, 'adverse'), (.0002, 'favorable')):
                    row = dict(start_utc=datetime.fromtimestamp(a/1000, timezone.utc).isoformat(),
                               end_utc=datetime.fromtimestamp((a+14*DAY)/1000, timezone.utc).isoformat(),
                               candidate=candidate, slippage_per_leg=slip, intrabar=intrabar,
                               **replay(data, a, a+14*DAY, candidate, slip, intrabar))
                    results.append(row)
                    print(json.dumps(row), flush=True)
    path = Path('../reports/risk-reward-research.json')
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(dict(symbols=SYMBOLS, results=results), indent=2)+'\n')


if __name__ == '__main__':
    main()
