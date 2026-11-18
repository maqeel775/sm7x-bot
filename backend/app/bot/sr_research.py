"""Stops behind support/resistance (swing pivots) for cross + risk_reward_v1.

Run from backend: .venv/bin/python -m app.bot.sr_research
Public data only; never submits orders.

Pre-registered before any result was read (18 November 2026):
  pivot       : a swing low is a bar whose low is below the two bars on each
                side; a swing high is the mirror. A pivot counts only once the
                two bars after it have closed (no look-ahead).
  stop        : long = just below the most recent confirmed swing low that is
                below entry, minus 0.1 ATR of that timeframe; short = mirror.
                Searched over the last 48 bars. No pivot, or a stop more than
                3% away, skips the signal. The live 0.4% / 1 ATR floor applies.
  candidates  : live 5-candle structure (baseline), fixed 1.2% floor (from
                stop_research), 15-minute pivots, 1-hour pivots.
  risk        : 2.50 USDT per trade, so a farther stop means a smaller position;
                the 1.5R target and the room filter follow the stop.
  acceptance  : best development expectancy; in the holdout it must beat the
                baseline's expectancy and make money at 0.02% and 0.05%.
"""
import json
from bisect import bisect_right
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

from app.bot.backtest import atr_series, resample
from app.bot.exit_research import DAY, MINUTE, SYMBOLS, load, replay
from app.bot.risk_reward_research import attach_signals

CANDIDATES = ('baseline', 'fixed_1.2pct', 'pivot_15m', 'pivot_1h')
PERIODS = (('development', datetime(2026, 11, 17, tzinfo=timezone.utc)),
           ('holdout', datetime(2026, 9, 22, tzinfo=timezone.utc)))


def pivots(rows: list[tuple], minutes: int):
    """(confirmed-at times, [(time, low pivot or None, high pivot or None, atr)])."""
    bars = resample(rows, minutes)
    atr = atr_series(bars)
    out = []
    for j in range(2, len(bars)-2):
        low, high = bars[j][3], bars[j][2]
        is_low = all(low < bars[k][3] for k in (j-2, j-1, j+1, j+2))
        is_high = all(high > bars[k][2] for k in (j-2, j-1, j+1, j+2))
        if (is_low or is_high) and atr[j+2]:
            confirmed = bars[j+2][0] + minutes*MINUTE
            out.append((confirmed, low if is_low else None, high if is_high else None, atr[j+2]))
    return [p[0] for p in out], out


def pivot_stop(side: int, price: float, t: int, table, minutes: int):
    times, rows = table
    i = bisect_right(times, t)  # pivots confirmed by t
    oldest = t - 48*minutes*MINUTE
    for k in range(i-1, -1, -1):
        confirmed, low, high, atr = rows[k]
        if confirmed < oldest:
            break
        level = low if side == 1 else high
        if level is None or (side == 1 and level >= price) or (side == -1 and level <= price):
            continue
        stop = level - .1*atr if side == 1 else level + .1*atr
        return stop if abs(price-stop)/price <= .03 else None
    return None


def with_pivots(data: dict, minutes: int) -> dict:
    rows = list(data['rows'].values())
    table = pivots(rows, minutes)
    out = {}
    for t, (side, atr, _, limit) in data['risk_reward'].items():
        price = data['rows'][t-MINUTE][4]
        stop = pivot_stop(side, price, t, table, minutes)
        if stop is not None:
            out[t] = side, atr, stop, limit
    return dict(data, risk_reward=out)


def main():
    cache = Path('/tmp/sm7x-exit-research')
    rows = []
    for label, end in PERIODS:
        end_ms = int(end.timestamp()*1000)
        for batch_end in (end_ms-28*DAY, end_ms):
            start = batch_end-28*DAY
            with ThreadPoolExecutor(max_workers=5) as pool:
                raw = dict(zip(SYMBOLS, pool.map(lambda s: load(s, start, batch_end, cache, 7), SYMBOLS)))
            base = {s: attach_signals(s, d) for s, d in raw.items()}
            sets = {'baseline': (base, .4), 'fixed_1.2pct': (base, 1.2),
                    'pivot_15m': ({s: with_pivots(d, 15) for s, d in base.items()}, .4),
                    'pivot_1h': ({s: with_pivots(d, 60) for s, d in base.items()}, .4)}
            for a in (start, start+14*DAY):
                for c in CANDIDATES:
                    data, floor = sets[c]
                    for slip in (.0002, .0005):
                        row = dict(period=label, candidate=c, slippage_per_leg=slip,
                                   start_utc=datetime.fromtimestamp(a/1000, timezone.utc).date().isoformat(),
                                   **replay(data, a, a+14*DAY, 'cross_risk_reward_v1', slip, stop_min_percent=floor))
                        rows.append(row)
                        print(json.dumps(row), flush=True)
    summary = {}
    for label, _ in PERIODS:
        for slip in (.0002, .0005):
            for c in CANDIDATES:
                part = [r for r in rows if r['period'] == label and r['candidate'] == c and r['slippage_per_leg'] == slip]
                n, net = sum(r['trades'] for r in part), sum(r['net'] for r in part)
                wins = sum(round(r['trades']*r['win_rate']/100) for r in part)
                summary.setdefault(f'{label}@{slip}', {})[c] = dict(
                    trades=n, net=round(net, 2), win_rate=round(100*wins/n, 1) if n else 0,
                    expectancy=round(net/n, 4) if n else 0)
    dev = summary['development@0.0002']
    chosen = max(dev, key=lambda k: dev[k]['expectancy'] if dev[k]['trades'] >= 40 else -1e9)
    hold, stress = summary['holdout@0.0002'], summary['holdout@0.0005']
    decision = dict(selected_on_development=chosen,
                    passed_holdout=hold[chosen]['expectancy'] > hold['baseline']['expectancy']
                    and hold[chosen]['net'] > 0 and stress[chosen]['net'] > 0)
    print(json.dumps(dict(summary=summary, decision=decision), indent=2))
    Path('../reports/sr-research.json').write_text(json.dumps(
        dict(symbols=SYMBOLS, decision=decision, summary=summary, results=rows), indent=2)+'\n')


if __name__ == '__main__':
    main()
