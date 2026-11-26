"""Does price move toward the target or the stop after real main-strategy entries? Research only.
Run from backend: PYTHONPATH=. .venv/bin/python -m app.bot.main_edge_check trades.json cache_dir
For each closed trade, d = |entry - initial stop|. On Bybit mainnet 1m candles, within 120 minutes,
which is touched first: entry +k*d in the trade direction (fav) or entry -k*d (adv), for k = 0.5 and 1."""
import json, sys, statistics
from pathlib import Path
from collections import defaultdict
from app.bot.trail_replay_research import minutes, MINUTE
trades = json.loads(Path(sys.argv[1]).read_text())
cache = Path(sys.argv[2])
by = defaultdict(list)
for t in trades: by[t['symbol']].append(t)
bars = {}
for s, rows in by.items():
    try:
        bars[s] = minutes(s, min(t['opened_ms'] for t in rows)//MINUTE*MINUTE - MINUTE, max(t['opened_ms'] for t in rows) + 180*MINUTE, cache)
    except Exception as e:
        bars[s] = {}
res = []
for t in trades:
    b = bars.get(t['symbol']) or {}
    m0 = t['opened_ms']//MINUTE*MINUTE
    bar0 = b.get(m0)
    if not bar0 or not bar0[2]*.998 <= t['entry'] <= bar0[1]*1.002: continue
    sign = 1 if t['side']=='Buy' else -1; d = abs(t['entry']-t['stop'])
    if d <= 0: continue
    r = dict(ex=t['ex'], side=t['side'], pnl=t['pnl'], day=t['opened_ms']//86400000, stop_pct=100*d/t['entry'])
    for k in (.5, 1.):
        up, dn = t['entry']+sign*k*d, t['entry']-sign*k*d; out='none'
        for m in range(m0+MINUTE, m0+121*MINUTE, MINUTE):
            x = b.get(m)
            if not x: continue
            fav = x[1] >= up if sign==1 else x[2] <= up
            adv = x[2] <= dn if sign==1 else x[1] >= dn
            if fav and adv: out='both'; break
            if fav: out='fav'; break
            if adv: out='adv'; break
        r[f'k{k}'] = out
    for h in (5, 15, 30, 60):
        x = b.get(m0 + h*MINUTE)
        r[f'm{h}'] = sign*(x[3]-t['entry'])/d if x else None
    res.append(r)
print('usable', len(res), 'of', len(trades))
def show(rows, label):
    if not rows: return
    line = f'{label:22s} n={len(rows):4d}'
    for k in ('k0.5','k1.0'):
        c = defaultdict(int)
        for r in rows: c[r[k]] += 1
        dec = c['fav']+c['adv']
        line += f" | {k}: fav {c['fav']:3d} adv {c['adv']:3d} both {c['both']:2d} none {c['none']:3d} fav%={100*c['fav']/dec if dec else 0:4.1f}"
    for h in (5,15,30,60):
        v=[r[f'm{h}'] for r in rows if r[f'm{h}'] is not None]
        line += f" | {h}m {statistics.mean(v):+.2f}R" if v else ''
    print(line)
show(res, 'all')
for ex in ('Bybit','WEEX','BingX'): show([r for r in res if r['ex']==ex], ex)
for s in ('Buy','Sell'): show([r for r in res if r['side']==s], s)
days = sorted({r['day'] for r in res}); half = days[len(days)//2]
show([r for r in res if r['day']<half], 'first half of period'); show([r for r in res if r['day']>=half], 'second half')
print('median stop %', round(statistics.median(r['stop_pct'] for r in res),3))
