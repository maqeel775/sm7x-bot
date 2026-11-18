"""Wider initial stops for the live cross + risk_reward_v1 setup.

Run from backend: .venv/bin/python -m app.bot.stop_research
Public data only; never submits orders.

Pre-registered before any result was read (18 November 2026). Only the stop
floor changes; risk per trade stays 2.50 USDT, so a wider stop means a smaller
position, and the 1.5R target and room filter move with it.
  candidates : (minimum stop %, ATR multiple) = (0.4, 1) live, (0.8, 1),
               (1.2, 1), (0.4, 1.5), (0.4, 2). The structure stop (last five
               candles' extreme + 0.1 ATR) still applies when it is wider.
  periods    : development 22 Sep - 17 Nov, holdout 28 Jul - 22 Sep 2026.
  acceptance : best development expectancy; in the holdout it must beat the
               live setting's expectancy and make money at 0.02% and 0.05%.
"""
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

from app.bot.exit_research import DAY, SYMBOLS, load, replay
from app.bot.risk_reward_research import attach_signals

CANDIDATES = ((.4, 1.), (.8, 1.), (1.2, 1.), (.4, 1.5), (.4, 2.))
PERIODS = (('development', datetime(2026, 11, 17, tzinfo=timezone.utc)),
           ('holdout', datetime(2026, 9, 22, tzinfo=timezone.utc)))


def name(c):
    return f'min {c[0]}% / {c[1]} ATR'


def main():
    cache = Path('/tmp/sm7x-exit-research')
    rows = []
    for label, end in PERIODS:
        end_ms = int(end.timestamp()*1000)
        for batch_end in (end_ms-28*DAY, end_ms):
            start = batch_end-28*DAY
            with ThreadPoolExecutor(max_workers=5) as pool:
                raw = dict(zip(SYMBOLS, pool.map(lambda s: load(s, start, batch_end, cache, 7), SYMBOLS)))
            data = {s: attach_signals(s, d) for s, d in raw.items()}
            for a in (start, start+14*DAY):
                for c in CANDIDATES:
                    for slip in (.0002, .0005):
                        row = dict(period=label, candidate=name(c), slippage_per_leg=slip,
                                   start_utc=datetime.fromtimestamp(a/1000, timezone.utc).date().isoformat(),
                                   **replay(data, a, a+14*DAY, 'cross_risk_reward_v1', slip,
                                            stop_min_percent=c[0], stop_atr=c[1]))
                        rows.append(row)
                        print(json.dumps(row), flush=True)
    summary = {}
    for label, _ in PERIODS:
        for slip in (.0002, .0005):
            for c in CANDIDATES:
                part = [r for r in rows if r['period'] == label and r['candidate'] == name(c) and r['slippage_per_leg'] == slip]
                n, net = sum(r['trades'] for r in part), sum(r['net'] for r in part)
                wins = sum(round(r['trades']*r['win_rate']/100) for r in part)
                summary.setdefault(f'{label}@{slip}', {})[name(c)] = dict(
                    trades=n, net=round(net, 2), win_rate=round(100*wins/n, 1) if n else 0,
                    expectancy=round(net/n, 4) if n else 0)
    dev = summary['development@0.0002']
    chosen = max(dev, key=lambda k: dev[k]['expectancy'] if dev[k]['trades'] >= 40 else -1e9)
    base, stress = summary['holdout@0.0002'], summary['holdout@0.0005']
    passed = (base[chosen]['expectancy'] > base[name(CANDIDATES[0])]['expectancy']
              and base[chosen]['net'] > 0 and stress[chosen]['net'] > 0)
    decision = dict(selected_on_development=chosen, passed_holdout=passed)
    print(json.dumps(dict(summary=summary, decision=decision), indent=2))
    Path('../reports/stop-research.json').write_text(json.dumps(
        dict(symbols=SYMBOLS, decision=decision, summary=summary, results=rows), indent=2)+'\n')


if __name__ == '__main__':
    main()
