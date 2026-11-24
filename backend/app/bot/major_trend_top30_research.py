"""Supertrend + EMA200 on the top 30 coins by market cap (CoinGecko, 25 Nov 2026) with Bybit
USDT perpetuals; stablecoins, wrapped tokens and exchange tokens excluded. Research only.

Same rules, costs and periods as major_trend_research. Caveat fixed before the run: today's
top-30 list did not exist in 2021 (survivorship bias), and coins listed later only contribute
from their listing date. Position caps are applied to the independent per-symbol trade lists in
opening order (larger market cap first on ties); a skipped trade is not replaced by a later one.

Run from backend: .venv/bin/python -m app.bot.major_trend_top30_research [cache_dir]
"""
import json
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

from app.bot import major_trend_research as base

TOP30 = ['BTCUSDT', 'ETHUSDT', 'BNBUSDT', 'XRPUSDT', 'SOLUSDT', 'TRXUSDT', 'HYPEUSDT', 'ZECUSDT',
         'XMRUSDT', 'DOGEUSDT', 'LINKUSDT', 'ADAUSDT', 'XLMUSDT', 'BCHUSDT', 'NEARUSDT', 'LTCUSDT',
         'CCUSDT', 'AVAXUSDT', 'UNIUSDT', 'GRAMUSDT', 'SUIUSDT', 'HBARUSDT', 'SHIB1000USDT', 'QNTUSDT',
         'TAOUSDT', 'MUSDT', '1000PEPEUSDT', 'AAVEUSDT', 'ONDOUSDT', 'ENAUSDT']
ORIGINAL6 = ['BTCUSDT', 'ETHUSDT', 'SOLUSDT', 'XRPUSDT', 'LTCUSDT', 'LINKUSDT']
CAPS = (None, 10, 6)


def capped(trades, cap):
    if cap is None:
        return trades
    rank = {s: i for i, s in enumerate(TOP30)}
    taken, open_until = [], []
    for t in sorted(trades, key=lambda t: (t['opened'], rank[t['symbol']])):
        open_until = [c for c in open_until if c > t['opened']]
        if len(open_until) < cap:
            taken.append(t)
            open_until.append(t['closed'])
    return taken


def concurrency(trades):
    events = sorted([(t['opened'], 1) for t in trades] + [(t['closed'], -1) for t in trades],
                    key=lambda e: (e[0], e[1]))
    time_at, current, last, peak = defaultdict(int), 0, events[0][0], 0
    for ts, delta in events:
        time_at[current] += ts - last
        last, current = ts, current + delta
        peak = max(peak, current)
    total = sum(time_at.values())
    share = lambda lo, hi: round(100 * sum(v for k, v in time_at.items() if lo <= k <= hi) / total)
    return dict(peak=peak, pct_time_0=share(0, 0), pct_1_5=share(1, 5), pct_6_10=share(6, 10),
                pct_11_plus=share(11, 999))


def main():
    cache = Path(sys.argv[1] if len(sys.argv) > 1 else '/tmp/sm7x-major-research')
    cache.mkdir(parents=True, exist_ok=True)
    data = {}
    for s in TOP30:
        data[s] = base.load(s, cache)
        print('loaded', s, len(data[s]['bars']), 'bars', flush=True)
    first = {s: datetime.fromtimestamp(d['bars'][0][0] / 1000, timezone.utc).date().isoformat()
             for s, d in data.items()}
    results = {}
    for long_only in (False, True):
        for mode in ('base', 'breakeven_1r', 'half_at_1r'):
            for slip in (.0002, .0005):
                trades = []
                for s in TOP30:
                    for t in base.simulate('supertrend', data[s], slip, long_only, mode):
                        if t['opened'] >= base.REPORT_START:
                            trades.append(dict(t, symbol=s))
                for universe, symbols in (('top30', TOP30), ('original6', ORIGINAL6)):
                    pool = [t for t in trades if t['symbol'] in symbols]
                    for cap in CAPS:
                        if universe == 'original6' and cap is not None:
                            continue
                        chosen = capped(pool, cap)
                        label = f"{universe}/supertrend{'_long' if long_only else ''}/{mode}/cap{cap or 'none'}@{slip}"
                        dev = [t for t in chosen if t['opened'] < base.DEV_END]
                        hold = [t for t in chosen if t['opened'] >= base.DEV_END]
                        years = defaultdict(list)
                        for t in chosen:
                            years[datetime.fromtimestamp(t['opened'] / 1000, timezone.utc).year].append(t)
                        months = (max(t['closed'] for t in chosen) - min(t['opened'] for t in chosen)) / (30 * 86400000)
                        results[label] = dict(
                            dev=base.stats(dev), holdout=base.stats(hold), all=base.stats(chosen),
                            trades_per_month=round(len(chosen) / months, 1),
                            years={y: base.stats(v)['net'] for y, v in sorted(years.items())},
                            by_symbol={s: base.stats([t for t in chosen if t['symbol'] == s]).get('net')
                                       for s in symbols},
                            concurrency=concurrency(chosen))
    out = dict(symbols=TOP30, first_bar=first, results=results)
    Path('../reports/major-trend-top30-research.json').write_text(json.dumps(out, indent=1))
    print(f'{len(results)} configurations written to reports/major-trend-top30-research.json')


if __name__ == '__main__':
    main()
