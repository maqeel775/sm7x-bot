"""Pre-registered 26 Nov 2026 before results: live trend (Supertrend flip + EMA200, 2 ATR stop, half at +1%,
breakeven at 1R) with a BTC filter. Primary: keep an altcoin trade only if BTC's 4h Supertrend on the same
closed signal candle points the same way. Secondary: BTC close vs its EMA200 points the same way.
BTC's own trades are unchanged. Max 4 open, cost 0.02%/0.05% slippage, dev 2021-2024, holdout 2025+."""
import json, sys
from pathlib import Path
from collections import defaultdict
from datetime import datetime, timezone
from app.bot import major_trend_research as base
from app.bot.trend import SYMBOLS
CACHE = Path(sys.argv[1])  # Run from backend: PYTHONPATH=. .venv/bin/python -m app.bot.trend_btc_filter_research <cache_dir>
H4 = base.H4
data = {s: json.loads((CACHE / f'{s}-4h-funding.json').read_text()) for s in SYMBOLS}
btc = data['BTCUSDT']['bars']
st = base.supertrend(btc); e = base.ema([b[4] for b in btc], 200)
btc_st = {b[0]: st[i] for i, b in enumerate(btc)}
btc_ema = {b[0]: (1 if b[4] > e[i] else -1) if e[i] else None for i, b in enumerate(btc)}
rank = {s: i for i, s in enumerate(SYMBOLS)}

def portfolio(ts, a, b, cap=4):
    open_, taken = [], []
    for t in sorted((t for t in ts if a <= t['opened'] < b), key=lambda t: (t['opened'], rank[t['sym']])):
        open_ = [c for c in open_ if c > t['opened']]
        if len(open_) >= cap: continue
        open_.append(t['closed']); taken.append(t)
    return taken

def stats(ts):
    w = [t for t in ts if t['r'] > 0]; eq = pk = dd = 0
    for t in sorted(ts, key=lambda t: t['closed']):
        eq += t['r']; pk = max(pk, eq); dd = max(dd, pk - eq)
    yrs = defaultdict(float); mon = defaultdict(float)
    for t in ts:
        d = datetime.fromtimestamp(t['opened'] / 1000, timezone.utc); yrs[d.year] += t['r']; mon[d.strftime('%Y-%m')] += t['r']
    l = [t for t in ts if t['r'] <= 0]
    return (f"{len(ts):4d} tr win {100*len(w)/len(ts):4.1f}% avgW {sum(t['r'] for t in w)/len(w):+.2f} avgL {sum(t['r'] for t in l)/len(l):+.2f} "
            f"total {sum(t['r'] for t in ts):+6.1f}R exp {sum(t['r'] for t in ts)/len(ts):+.3f} DD {dd:4.1f}R "
            f"+months {sum(v>0 for v in mon.values())}/{len(mon)} | " + ' '.join(f"{y}:{v:+.0f}" for y, v in sorted(yrs.items())))

for slip in (.0002, .0005):
    raw = []
    for s, d in data.items():
        for t in base.simulate('supertrend', d, slip, False, 'breakeven_1r', half_pct=1):
            raw.append(dict(t, sym=s))
    sets = {'live trend      ': raw,
            'BTC supertrend  ': [t for t in raw if t['sym'] == 'BTCUSDT' or btc_st.get(t['opened'] - H4) == t['side']],
            'BTC EMA200      ': [t for t in raw if t['sym'] == 'BTCUSDT' or btc_ema.get(t['opened'] - H4) == t['side']]}
    print(f'\n=== slippage {slip*100:.2f}%')
    for name, ts in sets.items():
        for label, (a, b) in (('dev ', (base.REPORT_START, base.DEV_END)), ('hold', (base.DEV_END, 10**14))):
            print(name, label, stats(portfolio(ts, a, b)))
    # side split, holdout
    for name, ts in list(sets.items())[:2]:
        for side in (1, -1):
            p = [t for t in portfolio(ts, base.DEV_END, 10**14) if t['side'] == side]
            print(name, 'hold', 'long ' if side == 1 else 'short', f"{len(p)} tr total {sum(t['r'] for t in p):+.1f}R")
