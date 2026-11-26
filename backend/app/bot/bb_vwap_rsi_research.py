"""Pre-registered 26 Nov 2026 before results. Bybit 1h candles, the 30 trend coins.
Entries (signal on a closed 1h candle, fill next open):
 BB+RSI : BB(20,2), RSI14. Long: prev close < lower band, close back > lower band, RSI rising. Short mirror.
 VWAP   : daily VWAP reset 00:00 UTC. Long: EMA50>EMA200, prev close > VWAP, this candle low <= VWAP < close,
          candle hour >= 2. Short mirror.
 RSI    : RSI14 crosses up through 30 -> long; crosses down through 70 -> short.
Same exit for all: stop 1.5 ATR14, target 1.5 ATR14 (1R), max 24 candles. Stop checked first in a candle.
Costs 0.055% taker + 0.02% (stress 0.05%) slippage per side, funding. Max 4 open, one per coin.
Dev 2023-2024, holdout 2025-01-01..now."""
import json, sys
from pathlib import Path
from collections import defaultdict
from datetime import datetime, timezone
# Run from backend: PYTHONPATH=. .venv/bin/python -m app.bot.bb_vwap_rsi_research (needs cache1h/ and cache/ in cwd)
from app.bot import major_trend_research as base
from app.bot.trend import SYMBOLS
H = 3600_000; FEE = .00055
D0 = int(datetime(2023,1,1,tzinfo=timezone.utc).timestamp()*1000)
D1 = int(datetime(2025,1,1,tzinfo=timezone.utc).timestamp()*1000)

def rsi(c, n=14):
    out=[None]*len(c); g=l=None
    for i in range(1,len(c)):
        d=c[i]-c[i-1]
        if i<n: continue
        if g is None:
            ds=[c[k]-c[k-1] for k in range(1,n+1)]; g=sum(max(x,0) for x in ds)/n; l=sum(max(-x,0) for x in ds)/n
        else: g=(g*(n-1)+max(d,0))/n; l=(l*(n-1)+max(-d,0))/n
        out[i]=100 if l==0 else 100-100/(1+g/l)
    return out

def bands(c, n=20, k=2):
    lo=[None]*len(c); hi=[None]*len(c)
    for i in range(n-1,len(c)):
        w=c[i-n+1:i+1]; m=sum(w)/n; sd=(sum((x-m)**2 for x in w)/n)**.5
        lo[i]=m-k*sd; hi[i]=m+k*sd
    return lo,hi

def vwap(bars):
    out=[]; day=None; pv=v=0
    for b in bars:
        d=b[0]//86400000
        if d!=day: day=d; pv=v=0
        tp=(b[2]+b[3]+b[4])/3; pv+=tp*b[5]; v+=b[5]
        out.append(pv/v if v else None)
    return out

def entries(name, bars):
    c=[b[4] for b in bars]; n=len(bars); sig=[0]*n
    if name=='BB+RSI':
        r=rsi(c); lo,hi=bands(c)
        for i in range(21,n):
            if None in (r[i],r[i-1],lo[i-1]): continue
            if c[i-1]<lo[i-1] and c[i]>lo[i] and r[i]>r[i-1]: sig[i]=1
            elif c[i-1]>hi[i-1] and c[i]<hi[i] and r[i]<r[i-1]: sig[i]=-1
    elif name=='VWAP':
        vw=vwap(bars); e50=base.ema(c,50); e200=base.ema(c,200)
        for i in range(1,n):
            if None in (vw[i],vw[i-1],e50[i],e200[i]) or (bars[i][0]//H)%24<2: continue
            if e50[i]>e200[i] and c[i-1]>vw[i-1] and bars[i][3]<=vw[i]<c[i]: sig[i]=1
            elif e50[i]<e200[i] and c[i-1]<vw[i-1] and bars[i][2]>=vw[i]>c[i]: sig[i]=-1
    elif name=='RSI':
        r=rsi(c)
        for i in range(1,n):
            if None in (r[i],r[i-1]): continue
            if r[i-1]<30<=r[i]: sig[i]=1
            elif r[i-1]>70>=r[i]: sig[i]=-1
    return sig

def run(sym, bars, funding, name, slip):
    sig=entries(name,bars); a=base.atr(bars); out=[]; i=0; n=len(bars)
    fi=0
    while i<n-1:
        s=sig[i]
        if not s or not a[i] or bars[i][0]<D0-H: i+=1; continue
        e0=bars[i+1][1]; u=1.5*a[i]; stop=e0-s*u; tgt=e0+s*u; entry=e0*(1+s*slip)
        j=i+1
        while True:
            b=bars[j]
            if (b[3]<=stop) if s==1 else (b[2]>=stop): fill=min(b[1],stop) if s==1 else max(b[1],stop); t=b[0]+H; break
            if (b[2]>=tgt) if s==1 else (b[3]<=tgt): fill=max(b[1],tgt) if s==1 else min(b[1],tgt); t=b[0]+H; break
            if j-i>=24 or j+1>=n: fill=bars[j+1][1] if j+1<n else b[4]; t=b[0]+H; break
            j+=1
        fill*=(1-s*slip)
        fund=-s*sum(r for ft,r in funding if bars[i+1][0]<=ft<t)
        pct=s*(fill-entry)/e0-FEE*(entry+fill)/e0+fund
        out.append(dict(sym=sym,side=s,opened=bars[i+1][0],closed=t,r=pct/(u/e0)))
        i=j+1
    return out

rank={s:k for k,s in enumerate(SYMBOLS)}
def portfolio(ts,a,b,cap=4):
    op=[]; tk=[]
    for t in sorted((t for t in ts if a<=t['opened']<b),key=lambda t:(t['opened'],rank[t['sym']])):
        op=[c for c in op if c>t['opened']]
        if len(op)>=cap: continue
        op.append(t['closed']); tk.append(t)
    return tk

def stats(ts):
    w=[t for t in ts if t['r']>0]; l=[t for t in ts if t['r']<=0]; eq=pk=dd=0
    for t in sorted(ts,key=lambda t:t['closed']): eq+=t['r']; pk=max(pk,eq); dd=max(dd,pk-eq)
    mon=defaultdict(float)
    for t in ts: mon[datetime.fromtimestamp(t['opened']/1000,timezone.utc).strftime('%Y-%m')]+=t['r']
    return (f"{len(ts):5d} tr win {100*len(w)/len(ts):4.1f}% avgW {sum(t['r'] for t in w)/len(w):+.2f} avgL {sum(t['r'] for t in l)/len(l):+.2f} "
            f"total {sum(t['r'] for t in ts):+7.1f}R exp {sum(t['r'] for t in ts)/len(ts):+.3f} DD {dd:5.1f}R +months {sum(v>0 for v in mon.values())}/{len(mon)}")

C1=Path('cache1h'); C4=Path('cache')
data={s:(json.loads((C1/f'{s}.json').read_text()), json.loads((C4/f'{s}-4h-funding.json').read_text())['funding']) for s in SYMBOLS}
for slip in (.0002,.0005):
    print(f'\n=== slippage {slip*100:.2f}%')
    for name in ('BB+RSI','VWAP','RSI'):
        ts=[t for s,(bars,f) in data.items() for t in run(s,bars,f,name,slip)]
        for lab,(a,b) in (('dev ',(D0,D1)),('hold',(D1,10**14))):
            print(f'{name:7s} {lab}', stats(portfolio(ts,a,b)))
