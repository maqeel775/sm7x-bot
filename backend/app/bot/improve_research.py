"""Reasoned follow-ups to the two near-break-even ideas, judged on unseen data.

Run from backend: .venv/bin/python -m app.bot.improve_research
Public data only; never submits orders.

Pre-registered before any result was read (18 November 2026). Each change has
a reason fixed in advance, not a parameter search:

  cross_live      : live setup now, 3m cross + risk_reward_v1 + 1.2% minimum
                    stop (reference).
  cross_15m       : + 15m EMA9/21 trend confirm. Reason: the 15m filter and the
                    1.2% stop each helped separately; a wider stop needs a
                    stronger trend to reach its farther target.
  cross_15m_limit : + limit (maker) entry at the signal close for one candle.
                    Reason: maker entries cut costs in every earlier window.
  funding_top10   : funding fade unchanged, but only the 10 most liquid
                    perpetuals. Reason: on 50 coins, extreme funding in small
                    coins often marks a squeeze that keeps going, while
                    liquid majors revert more.
  funding_top10_confirm : + price confirmation: fade the crowded longs only
                    when the last closed hourly close is below the close 4
                    hours earlier (mirror for shorts). Reason: wait until the
                    crowd is already losing instead of fading a running move.

Periods: A = 22 Sep-17 Nov and B = 28 Jul-22 Sep (both already seen),
C = 2 Jun-28 Jul 2026 (never used before). Selection is by combined A+B
expectancy, one finalist per family. The verdict uses only C: a finalist
passes if it makes money at 0.02% and 0.05% slippage with at least 30 trades,
and, for the cross family, beats cross_live's C expectancy.
"""
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

from app.bot import exit_research
from app.bot.backtest import top_pairs
from app.bot.entry_research import features, passes
from app.bot.exit_research import DAY, load, replay
from app.bot.risk_reward_research import attach_signals
from app.bot.signal_research import HOLD, HOUR, at, funding_signals, hourly_context

FIVE = ('BTCUSDT', 'ETHUSDT', 'SOLUSDT', 'XRPUSDT', 'ADAUSDT')
CROSS = ('cross_live', 'cross_15m', 'cross_15m_limit')
FUNDING = ('funding_top10', 'funding_top10_confirm')
PERIODS = (('A', datetime(2026, 11, 17, tzinfo=timezone.utc)),
           ('B', datetime(2026, 9, 22, tzinfo=timezone.utc)),
           ('C', datetime(2026, 7, 28, tzinfo=timezone.utc)))
CACHE = Path('/tmp/sm7x-exit-research')


def confirmed(signals: dict, context) -> dict:
    """Keep a fade only if the last closed hour already moved against the crowd."""
    out = {}
    for t, (side, risk) in signals.items():
        now, before = at(context, t), at(context, t-4*HOUR)
        if now and before and side*(now[0]-before[0]) > 0:
            out[t] = side, risk
    return out


def batch(symbols, start, end):
    def fetch(s):
        try:
            return s, load(s, start, end, CACHE, 7)
        except (ValueError, RuntimeError) as error:
            print(f'skip {s}: {error}', flush=True)
            return s, None
    with ThreadPoolExecutor(max_workers=5) as pool:
        return {s: d for s, d in pool.map(fetch, symbols) if d is not None}


def run(label, end, top10):
    rows = []
    end_ms = int(end.timestamp()*1000)
    for batch_end in (end_ms-28*DAY, end_ms):
        start = batch_end-28*DAY
        stamp = lambda a: datetime.fromtimestamp(a/1000, timezone.utc).date().isoformat()

        raw = batch(FIVE, start, batch_end)
        exit_research.SYMBOLS = tuple(s for s in FIVE if s in raw)
        base = {s: dict(attach_signals(s, d), features=features(list(d['rows'].values()))) for s, d in raw.items()}
        trend = {s: dict(d, risk_reward={t: v for t, v in d['risk_reward'].items()
                                          if passes('confirm_15m', v[0], d['features'].get(t))})
                 for s, d in base.items()}
        cross = {'cross_live': (base, {}), 'cross_15m': (trend, {}),
                 'cross_15m_limit': (trend, dict(limit_wait_minutes=3, entry_fee=.0002))}
        for a in (start, start+14*DAY):
            for name, (data, extra) in cross.items():
                for slip in (.0002, .0005):
                    r = replay(data, a, a+14*DAY, 'cross_risk_reward_v1', slip, stop_min_percent=1.2, **extra)
                    rows.append(dict(period=label, candidate=name, slippage_per_leg=slip, start_utc=stamp(a), **r))
                    print(json.dumps(rows[-1]), flush=True)

        raw = batch(top10, start, batch_end)
        exit_research.SYMBOLS = tuple(s for s in top10 if s in raw)
        plain, gated = {}, {}
        for s, d in raw.items():
            context = hourly_context(list(d['rows'].values()))
            signals = funding_signals(d['rates'], context)
            plain[s] = dict(rows=d['rows'], rates=d['rates'], breakout=signals, cross={})
            gated[s] = dict(plain[s], breakout=confirmed(signals, context))
        for a in (start, start+14*DAY):
            for name, data in (('funding_top10', plain), ('funding_top10_confirm', gated)):
                for slip in (.0002, .0005):
                    r = replay(data, a, a+14*DAY, 'breakout_fixed_1.5R', slip, max_hold_minutes=HOLD)
                    rows.append(dict(period=label, candidate=name, slippage_per_leg=slip, start_utc=stamp(a),
                                     symbols=len(data), **r))
                    print(json.dumps(rows[-1]), flush=True)
        del raw, plain, gated, base, trend
    return rows


def totals(rows, periods, name, slip):
    part = [r for r in rows if r['period'] in periods and r['candidate'] == name and r['slippage_per_leg'] == slip]
    n, net = sum(r['trades'] for r in part), sum(r['net'] for r in part)
    wins = sum(round(r['trades']*r['win_rate']/100) for r in part)
    return dict(trades=n, net=round(net, 2), win_rate=round(100*wins/n, 1) if n else 0,
                expectancy=round(net/n, 4) if n else 0, fortnights_positive=sum(r['net'] > 0 for r in part))


def main():
    top10 = [s for s, _ in top_pairs(10)]
    print('top10', top10, flush=True)
    rows = [r for label, end in PERIODS for r in run(label, end, top10)]
    names = CROSS + FUNDING
    summary = {f'{p}@{s}': {n: totals(rows, p, n, s) for n in names}
               for p in ('A', 'B', 'AB', 'C') for s in (.0002, .0005)}
    ab = summary['AB@0.0002']
    finalists = {family: max(members, key=lambda n: ab[n]['expectancy'])
                 for family, members in (('cross', CROSS[1:]), ('funding', FUNDING))}
    c, cs = summary['C@0.0002'], summary['C@0.0005']
    verdict = {}
    for family, n in finalists.items():
        ok = c[n]['trades'] >= 30 and c[n]['net'] > 0 and cs[n]['net'] > 0
        if family == 'cross':
            ok = ok and c[n]['expectancy'] > c['cross_live']['expectancy']
        verdict[n] = ok
    print(json.dumps(dict(finalists=finalists, passed=verdict, summary=summary), indent=2))
    Path('../reports/improve-research.json').write_text(json.dumps(dict(
        top10=top10, finalists=finalists, passed=verdict, summary=summary, results=rows), indent=2)+'\n')


if __name__ == '__main__':
    main()
