"""Hourly relative strength, equal USDT legs, one pair. Uses local Bybit research cache."""
import json
from collections import defaultdict
from pathlib import Path

HOUR = 3600000
LEG = 100
CACHE = Path('/tmp/sm7x-exit-research')


def load_panel():
    bars, rates = defaultdict(dict), defaultdict(dict)
    blocks = defaultdict(list)
    for path in CACHE.glob('*-warmup7.json'):
        symbol, start, end, _ = path.name.split('-')
        blocks[int(start), int(end)].append((symbol, path))
    periods = sorted(k for k, paths in blocks.items() if len(paths) == 50)
    assert len(periods) == 4 and all(a[1] == b[0] for a,b in zip(periods,periods[1:]))
    for start, end in periods:
        for symbol, path in blocks[start,end]:
            raw = json.loads(path.read_bytes())
            funding = {int(t):v for t,v in raw['funding'].items() if start <= int(t) < end}
            times = sorted(funding)
            if not times or max(b-a for a,b in zip([start]+times,times+[end])) > 8*HOUR:
                continue
            rates[symbol].update(funding)
            rows = raw['rows']
            for i in range(0,len(rows)-59,60):
                group = rows[i:i+60]
                t = group[0][0]
                if t%HOUR or any(row[0] != t+j*60000 for j,row in enumerate(group)):
                    continue
                if t >= start or start == periods[0][0]:
                    bars[symbol][t] = (group[0][1], group[-1][4], sum(r[4]*r[5] for r in group))
    return bars,rates,periods


def replay(bars,rates,periods,slip):
    start,end = periods[0][0],periods[-1][1]
    active = None
    results = []
    fee = .00055
    equity = peak = dd = 0.
    for t in range(start,end,HOUR):
        eligible = []
        for s,history in bars.items():
            if t not in history or any(t-i*HOUR not in history for i in range(1,26)):
                continue
            turnover = sum(history[t-i*HOUR][2] for i in range(1,25))
            ret = history[t-HOUR][1]/history[t-25*HOUR][1]-1
            eligible.append((turnover,s,ret))
        ranked = [s for _,s,_ in sorted(sorted(eligible,reverse=True)[:20],key=lambda x:x[2],reverse=True)]
        if len(ranked)<20:
            raise ValueError('Incomplete eligible universe')
        if active:
            long, short, pl, ps, carry = active
            x,y = bars[long][t][0],bars[short][t][0]
            carry += LEG*(-rates[long].get(t,0)*x/pl + rates[short].get(t,0)*y/ps)
            active[-1] = carry
            net = LEG*((x*(1-slip)/pl-1)+(1-y*(1+slip)/ps)) + carry - fee*LEG*(2+x*(1-slip)/pl+y*(1+slip)/ps)
            peak = max(peak,equity+net)
            dd = max(dd,peak-equity-net)
            if long not in ranked[:3] or short not in ranked[-3:] or t == end-HOUR:
                results.append((t,net))
                equity += net
                active = None
        if active is None and t < end-HOUR:
            long,short = ranked[0],ranked[-1]
            active = [long,short,bars[long][t][0]*(1+slip),bars[short][t][0]*(1-slip),0.]
    return dict(setups=len(results),net=round(equity,2),wins=sum(p>0 for _,p in results),
                hourly_drawdown=round(dd,2),block_net=[round(sum(p for t,p in results if a<=t<b),2) for a,b in periods])


if __name__ == '__main__':
    bars,rates,blocks = load_panel()
    print({s:replay(bars,rates,blocks,s) for s in (.0002,.0005)})
