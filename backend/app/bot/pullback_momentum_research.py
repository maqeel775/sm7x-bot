"""Pre-registered (26 Nov 2026, before any result): two new ideas on cached Bybit 4h top-30 data.
Costs: 0.055% taker + slip per side (0.02% base, 0.05% stress), funding paid/received.
Each trade risks 1R = 2 ATR14 stop. Portfolio: max 4 open, first come (market cap order on ties).
Dev 2021-2024, holdout 2025-01-01 .. now.
A pullback: trend = close vs EMA200. Short if close<EMA200 and RSI2>90; long if close>EMA200 and RSI2<10.
  Enter next open. Exit: close crosses SMA5 back in our favour (short: close<SMA5, long: close>SMA5),
  or 10 bars max, or 2-ATR stop.
B xs_mom: every UTC day close, rank coins by 14-day return; long top 3, short bottom 3, hold 7 days
  (overlapping cohorts, so each day adds one cohort). Equal risk via 2 ATR stop per leg; exit at 7 days or stop.
Baseline: live trend (Supertrend flip + EMA200, 2 ATR stop, half at +1%, breakeven at 1R).
"""
import json, sys
from pathlib import Path
from collections import defaultdict
from datetime import datetime, timezone
# Run from backend: PYTHONPATH=. .venv/bin/python -m app.bot.pullback_momentum_research <cache_dir>
from app.bot import major_trend_research as base
from app.bot.trend import SYMBOLS
CACHE = Path(sys.argv[1]) if len(sys.argv) > 1 else Path('cache')
H4, DAY = base.H4, base.DAY
DEV_END = base.DEV_END; REP = base.REPORT_START
FEE = .00055

def rsi(c, n=2):
    out=[None]*len(c); g=l=None
    for i in range(1,len(c)):
        d=c[i]-c[i-1]; up=max(d,0); dn=max(-d,0)
        if i<n: continue
        if g is None:
            ds=[c[k]-c[k-1] for k in range(1,n+1)]; g=sum(max(x,0) for x in ds)/n; l=sum(max(-x,0) for x in ds)/n
        else: g=(g*(n-1)+up)/n; l=(l*(n-1)+dn)/n
        out[i]=100 if l==0 else 100-100/(1+g/l)
    return out

def fund_between(funding, t0, t1):
    return [r for t,r in funding if t0 <= t < t1]

def trade(sym, side, i, bars, a, funding, slip, exit_fn, max_bars):
    """Enter at bars[i+1] open; returns dict with R result."""
    if i+1 >= len(bars) or not a[i]: return None
    e0 = bars[i+1][1]; unit = 2*a[i]; stop = e0 - side*unit
    entry = e0*(1+side*slip)
    j = i+1
    while True:
        b = bars[j]
        if (b[3] <= stop) if side==1 else (b[2] >= stop):
            fill = min(b[1],stop) if side==1 else max(b[1],stop); t=b[0]; why='stop'; break
        if exit_fn(j) or j-(i+1)+1 >= max_bars or j+1 >= len(bars):
            if j+1 >= len(bars): fill=b[4]; t=b[0]+H4; why='end'
            else: fill=bars[j+1][1]; t=bars[j+1][0]; why='exit'
            break
        j += 1
    fill *= (1-side*slip)
    gross = side*(fill-entry)/e0
    fees = FEE*(entry+fill)/e0
    fund = -side*sum(fund_between(funding, bars[i+1][0], t))
    pct = gross - fees + fund
    return dict(sym=sym, side=side, opened=bars[i+1][0], closed=t, r=pct/(unit/e0), pct=pct, why=why)

def pullback(sym, data, slip):
    bars=data['bars']; c=[b[4] for b in bars]; e=base.ema(c,200); r2=rsi(c,2); a=base.atr(bars)
    sma5=[None]*4+[sum(c[k-4:k+1])/5 for k in range(4,len(c))]
    out=[]; busy=-1
    for i in range(201,len(bars)-1):
        if bars[i][0] <= busy or None in (e[i],r2[i],a[i]): continue
        side = -1 if c[i]<e[i] and r2[i]>90 else 1 if c[i]>e[i] and r2[i]<10 else 0
        if not side: continue
        t=trade(sym,side,i,bars,a,data['funding'],slip,lambda j,s=side:(c[j]<sma5[j]) if s==-1 else (c[j]>sma5[j]),10)
        if t: out.append(t); busy=t['closed']
    return out

def xs_mom(all_data, slip):
    idx={s:{b[0]:k for k,b in enumerate(d['bars'])} for s,d in all_data.items()}
    atrs={s:base.atr(d['bars']) for s,d in all_data.items()}
    days=sorted({b[0] for d in all_data.values() for b in d['bars'] if (b[0]+H4)%DAY==0})
    out=[]
    for t in days:
        ranks=[]
        for s,d in all_data.items():
            k=idx[s].get(t); k0=idx[s].get(t-14*DAY)
            if k is None or k0 is None or k<200: continue
            ranks.append((d['bars'][k][4]/d['bars'][k0][4]-1, s, k))
        if len(ranks)<10: continue
        ranks.sort()
        for side,group in ((1,ranks[-3:]),(-1,ranks[:3])):
            for _,s,k in group:
                tr=trade(s,side,k,all_data[s]['bars'],atrs[s],all_data[s]['funding'],slip,lambda j:False,42)
                if tr: out.append(tr)
    return out

def baseline(sym,data,slip):
    ts=base.simulate('supertrend',data,slip,False,'breakeven_1r',half_pct=1)
    return [dict(sym=sym,side=t['side'],opened=t['opened'],closed=t['closed'],r=t['r'],why=t['reason']) for t in ts]

def portfolio(trades, start, end, cap=4):
    rank={s:i for i,s in enumerate(SYMBOLS)}
    open_=[]; taken=[]
    for t in sorted((t for t in trades if start<=t['opened']<end), key=lambda t:(t['opened'],rank.get(t['sym'],99))):
        open_=[c for c in open_ if c>t['opened']]
        if len(open_)>=cap: continue
        open_.append(t['closed']); taken.append(t)
    return taken

def stats(ts):
    if not ts: return 'no trades'
    w=[t for t in ts if t['r']>0]; eq=pk=dd=0
    for t in sorted(ts,key=lambda t:t['closed']):
        eq+=t['r']; pk=max(pk,eq); dd=max(dd,pk-eq)
    yrs=defaultdict(float)
    for t in ts: yrs[datetime.fromtimestamp(t['opened']/1000,timezone.utc).year]+=t['r']
    aw=sum(t['r'] for t in w)/len(w) if w else 0; l=[t for t in ts if t['r']<=0]; al=sum(t['r'] for t in l)/len(l) if l else 0
    return (f"{len(ts):5d} trades win {100*len(w)/len(ts):4.1f}% avgW {aw:+.2f}R avgL {al:+.2f}R "
            f"total {sum(t['r'] for t in ts):+7.1f}R exp {sum(t['r'] for t in ts)/len(ts):+.3f}R maxDD {dd:.1f}R | "
            + ' '.join(f"{y}:{v:+.0f}" for y,v in sorted(yrs.items())))

data={s:json.loads((CACHE/f'{s}-4h-funding.json').read_text()) for s in SYMBOLS if (CACHE/f'{s}-4h-funding.json').exists()}
print('symbols', len(data))
NOW=10**14
for slip in (.0002,.0005):
    print(f'\n=== slippage {slip*100:.2f}% per side')
    sets={'A pullback':[t for s,d in data.items() for t in pullback(s,d,slip)],
          'B xs_mom':xs_mom(data,slip),
          'live trend':[t for s,d in data.items() for t in baseline(s,d,slip)]}
    for name,ts in sets.items():
        for label,(a,b) in (('dev ',(REP,DEV_END)),('hold',(DEV_END,NOW))):
            cap = None if name=='B xs_mom' else 4
            print(f'{name:11s} {label} ', stats(portfolio(ts,a,b,cap if cap else 10**6)))
