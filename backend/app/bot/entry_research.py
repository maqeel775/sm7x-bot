"""Entry-quality filters for the live 3-minute cross + risk_reward_v1 exits.

Run from backend: .venv/bin/python -m app.bot.entry_research
Public data only; never submits orders.

Pre-registered before any result was read (18 November 2026):
  - Filters are fixed below; no thresholds are tuned after seeing results.
  - Development: 22 Sep - 17 Nov 2026 (already inspected by earlier studies).
  - Fresh holdout: 28 Jul - 22 Sep 2026, never used before. Every filter is
    reported there, but only the development-selected filter is the candidate.
  - A filter is recommended only if, in the holdout at base slippage, its
    expectancy per trade beats the baseline AND is positive at 0.05% stress
    slippage. Otherwise the conclusion is "no validated improvement".

Filters, applied to existing cross signals at the signal candle close:
  trend_slope : hourly EMA50 moved in the trade direction over the last 3 hours
  no_chase    : signal close within 1.0 ATR(14) of the 3-minute EMA21
  confirm_15m : last closed 15-minute EMA9/EMA21 and close agree with the side
  strong_vol  : signal volume at least 1.5x its 20-candle average
  not_choppy  : 3-minute efficiency ratio over 20 candles at least 0.30
  combined    : trend_slope + no_chase + confirm_15m
"""
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

from app.bot.backtest import _get, atr_series, ema, resample
from app.bot.exit_research import DAY, MINUTE, SYMBOLS, load, replay
from app.bot.risk_reward_research import attach_signals

FILTERS = ('baseline', 'trend_slope', 'no_chase', 'confirm_15m', 'strong_vol', 'not_choppy', 'combined')
DEV_END = datetime(2026, 11, 17, tzinfo=timezone.utc)
HOLDOUT_END = datetime(2026, 9, 22, tzinfo=timezone.utc)


def features(rows: list[tuple]) -> dict:
    """Per signal time t (3-minute close): values known at t, no look-ahead."""
    bars, quarter, hours = resample(rows, 3), resample(rows, 15), resample(rows, 60)
    closes = [b[4] for b in bars]
    slow = ema(closes, 21)
    atr = atr_series(bars)
    q_close = [b[4] for b in quarter]
    q_fast, q_slow = ema(q_close, 9), ema(q_close, 21)
    trend = ema([h[4] for h in hours], 50)
    out, q, h = {}, -1, -1
    for i in range(21, len(bars)):
        t = bars[i][0] + 3*MINUTE
        while q+1 < len(quarter) and quarter[q+1][0] + 15*MINUTE <= t:
            q += 1
        while h+1 < len(hours) and hours[h+1][0] + 60*MINUTE <= t:
            h += 1
        path = sum(abs(closes[j]-closes[j-1]) for j in range(i-19, i+1))
        average = sum(b[5] for b in bars[i-20:i]) / 20
        out[t] = dict(
            slope=(trend[h]-trend[h-3]) if h >= 3 and None not in (trend[h], trend[h-3]) else None,
            stretch=(closes[i]-slow[i])/atr[i] if slow[i] is not None and atr[i] else None,
            q_trend=(1 if q_fast[q] > q_slow[q] and q_close[q] > q_slow[q] else
                     -1 if q_fast[q] < q_slow[q] and q_close[q] < q_slow[q] else 0)
            if q >= 0 and None not in (q_fast[q], q_slow[q]) else 0,
            volume=bars[i][5]/average if average > 0 else 0,
            efficiency=abs(closes[i]-closes[i-20])/path if path > 0 else 0)
    return out


def passes(name: str, side: int, f: dict | None) -> bool:
    if name == 'baseline':
        return True
    if f is None:
        return False
    checks = {
        'trend_slope': f['slope'] is not None and side*f['slope'] > 0,
        'no_chase': f['stretch'] is not None and abs(f['stretch']) <= 1.0,
        'confirm_15m': f['q_trend'] == side,
        'strong_vol': f['volume'] >= 1.5,
        'not_choppy': f['efficiency'] >= .30,
    }
    if name == 'combined':
        return checks['trend_slope'] and checks['no_chase'] and checks['confirm_15m']
    return checks[name]


def filtered(data: dict, name: str) -> dict:
    out = {}
    for s, d in data.items():
        keep = {t: v for t, v in d['risk_reward'].items() if passes(name, v[0], d['features'].get(t))}
        out[s] = dict(d, risk_reward=keep)
    return out


def run_period(label: str, end: datetime, cache: Path) -> list[dict]:
    rows = []
    end_ms = int(end.timestamp()*1000)
    for batch_end in (end_ms-28*DAY, end_ms):
        start = batch_end-28*DAY
        with ThreadPoolExecutor(max_workers=5) as pool:
            raw = dict(zip(SYMBOLS, pool.map(lambda s: load(s, start, batch_end, cache, 7), SYMBOLS)))
        data = {s: dict(attach_signals(s, d), features=features(list(d['rows'].values())))
                for s, d in raw.items()}
        for a in (start, start+14*DAY):
            for name in FILTERS:
                subset = filtered(data, name)
                for slip in (.0002, .0005):
                    row = dict(period=label, filter=name, slippage_per_leg=slip,
                               start_utc=datetime.fromtimestamp(a/1000, timezone.utc).date().isoformat(),
                               **replay(subset, a, a+14*DAY, 'cross_risk_reward_v1', slip))
                    rows.append(row)
                    print(json.dumps(row), flush=True)
    return rows


def totals(rows: list[dict], period: str, slip: float) -> dict:
    out = {}
    for name in FILTERS:
        part = [r for r in rows if r['period'] == period and r['filter'] == name and r['slippage_per_leg'] == slip]
        trades = sum(r['trades'] for r in part)
        net = sum(r['net'] for r in part)
        wins = sum(round(r['trades']*r['win_rate']/100) for r in part)
        out[name] = dict(trades=trades, net=round(net, 2), win_rate=round(100*wins/trades, 1) if trades else 0,
                         expectancy=round(net/trades, 4) if trades else 0,
                         fortnights_positive=sum(r['net'] > 0 for r in part))
    return out


def main():
    if int(DEV_END.timestamp()) > int(_get('/v5/market/time', {})['timeSecond']):
        raise ValueError('Research end must be in the past')
    cache = Path('/tmp/sm7x-exit-research')
    cache.mkdir(parents=True, exist_ok=True)
    rows = run_period('development', DEV_END, cache) + run_period('holdout', HOLDOUT_END, cache)
    summary = {f'{p}@{s}': totals(rows, p, s) for p in ('development', 'holdout') for s in (.0002, .0005)}
    print(json.dumps(summary, indent=2))
    output = Path('../reports/entry-research.json')
    output.write_text(json.dumps(dict(symbols=SYMBOLS, filters=FILTERS, summary=summary, results=rows), indent=2)+'\n')


if __name__ == '__main__':
    main()
