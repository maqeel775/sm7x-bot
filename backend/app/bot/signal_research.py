"""New signal ideas: funding-rate extremes and relative strength.

Run from backend: .venv/bin/python -m app.bot.signal_research
Public data only; never submits orders.

Pre-registered before any result was read (18 November 2026):
  funding_fade : after a funding settlement, short when the settled rate is
                 above both 0.01% and the 90th percentile of that symbol's
                 previous settlements (up to 90, at least 21); long when it is
                 below both 0 and the 10th percentile. Crowded side is faded.
  rel_strength : every 4 hours, rank the five symbols by 24-hour return. Long
                 the strongest if its return is positive and its hourly close
                 is above hourly EMA50; short the weakest if its return is
                 negative and its close is below EMA50.
  Both: market entry one minute after the signal, stop distance
  max(hourly ATR14, 0.5% of price), fixed 1.5R target, 24-hour hold limit,
  2.50 USDT planned risk, at most two positions, taker fees, historical
  funding, adverse intrabar order.
  Data: development 22 Sep - 17 Nov 2026, holdout 28 Jul - 22 Sep 2026.
  Acceptance: an idea passes only if it makes money in BOTH periods at both
  0.02% and 0.05% slippage, with at least 20 trades in each period.
"""
import json
from bisect import bisect_left
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

from app.bot.backtest import _get, atr_series, ema, resample
from app.bot.exit_research import DAY, MINUTE, SYMBOLS, load, replay

HOUR = 60*MINUTE
IDEAS = ('funding_fade', 'rel_strength')
HOLD = 1440
DEV_END = datetime(2026, 11, 17, tzinfo=timezone.utc)
HOLDOUT_END = datetime(2026, 9, 22, tzinfo=timezone.utc)


def hourly_context(rows: list[tuple]):
    """Hourly bars plus, per bar close time, (close, EMA50, ATR14)."""
    hours = resample(rows, 60)
    trend, atr = ema([h[4] for h in hours], 50), atr_series(hours)
    closes = [h[0] + HOUR for h in hours]
    return closes, [(h[4], trend[i], atr[i]) for i, h in enumerate(hours)]


def at(context, t):
    """Latest hourly values fully closed by t, or None."""
    closes, values = context
    i = bisect_left(closes, t+1) - 1
    return values[i] if i >= 0 and None not in values[i] else None


def risk(close, atr):
    return max(atr, close*.005)


def funding_signals(rates: dict, context) -> dict:
    out, history = {}, []
    for t in sorted(rates):
        rate = rates[t]
        if len(history) >= 21:
            past = sorted(history[-90:])
            high, low = past[int(.9*(len(past)-1))], past[int(.1*(len(past)-1))]
            side = -1 if rate > max(.0001, high) else 1 if rate < min(0., low) else 0
            hour = at(context, t)
            if side and hour:
                out[t+MINUTE] = side, risk(hour[0], hour[2])
        history.append(rate)
    return out


def strength_signals(contexts: dict, start: int, end: int) -> dict:
    out = {s: {} for s in contexts}
    first = (start // (4*HOUR) + 1) * 4*HOUR
    for t in range(first, end, 4*HOUR):
        ranked = []
        for s, context in contexts.items():
            now, before = at(context, t), at(context, t-24*HOUR)
            if now and before:
                ranked.append((now[0]/before[0]-1, s, now))
        if len(ranked) < 3:
            continue
        ranked.sort()
        change, s, (close, trend, atr) = ranked[-1]
        if change > 0 and close > trend:
            out[s][t+MINUTE] = 1, risk(close, atr)
        change, s, (close, trend, atr) = ranked[0]
        if change < 0 and close < trend:
            out[s][t+MINUTE] = -1, risk(close, atr)
    return out


def run_period(label: str, end: datetime, cache: Path) -> list[dict]:
    results = []
    end_ms = int(end.timestamp()*1000)
    for batch_end in (end_ms-28*DAY, end_ms):
        start = batch_end-28*DAY
        with ThreadPoolExecutor(max_workers=5) as pool:
            raw = dict(zip(SYMBOLS, pool.map(lambda s: load(s, start, batch_end, cache, 7), SYMBOLS)))
        contexts = {s: hourly_context(list(d['rows'].values())) for s, d in raw.items()}
        ideas = {'funding_fade': {s: funding_signals(d['rates'], contexts[s]) for s, d in raw.items()},
                 'rel_strength': strength_signals(contexts, start, batch_end)}
        for a in (start, start+14*DAY):
            for idea in IDEAS:
                data = {s: dict(d, breakout=ideas[idea][s]) for s, d in raw.items()}
                for slip in (.0002, .0005):
                    row = dict(period=label, idea=idea, slippage_per_leg=slip,
                               start_utc=datetime.fromtimestamp(a/1000, timezone.utc).date().isoformat(),
                               **replay(data, a, a+14*DAY, 'breakout_fixed_1.5R', slip, max_hold_minutes=HOLD))
                    results.append(row)
                    print(json.dumps(row), flush=True)
    return results


def totals(rows, period, slip):
    out = {}
    for idea in IDEAS:
        part = [r for r in rows if r['period'] == period and r['idea'] == idea and r['slippage_per_leg'] == slip]
        trades, net = sum(r['trades'] for r in part), sum(r['net'] for r in part)
        wins = sum(round(r['trades']*r['win_rate']/100) for r in part)
        out[idea] = dict(trades=trades, net=round(net, 2), win_rate=round(100*wins/trades, 1) if trades else 0,
                         expectancy=round(net/trades, 4) if trades else 0,
                         fortnights_positive=sum(r['net'] > 0 for r in part),
                         time_exits=sum(r['time_exits'] for r in part))
    return out


def decide(summary):
    return {idea: all(summary[k][idea]['net'] > 0 and summary[k][idea]['trades'] >= 20 for k in summary)
            for idea in IDEAS}


def main():
    if int(DEV_END.timestamp()) > int(_get('/v5/market/time', {})['timeSecond']):
        raise ValueError('Research end must be in the past')
    cache = Path('/tmp/sm7x-exit-research')
    cache.mkdir(parents=True, exist_ok=True)
    rows = run_period('development', DEV_END, cache) + run_period('holdout', HOLDOUT_END, cache)
    summary = {f'{p}@{s}': totals(rows, p, s) for p in ('development', 'holdout') for s in (.0002, .0005)}
    decision = decide(summary)
    print(json.dumps(dict(summary=summary, passed=decision), indent=2))
    Path('../reports/signal-research.json').write_text(
        json.dumps(dict(symbols=SYMBOLS, hold_minutes=HOLD, passed=decision,
                        summary=summary, results=rows), indent=2)+'\n')


if __name__ == '__main__':
    main()
