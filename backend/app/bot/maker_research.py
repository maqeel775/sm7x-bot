"""Signal timeframe x entry order type for the cross + risk_reward_v1 setup.

Run from backend: .venv/bin/python -m app.bot.maker_research
Public data only; never submits orders.

Pre-registered before any result was read (18 November 2026):
  candidates  : 3m, 15m and 60m EMA9/21 cross signals (hourly EMA50 trend, same
                volume/RSI rules and structural risk_reward_v1 exits), each
                entered by market order or by a resting limit at the signal
                close for one signal candle. A limit pays maker fee 0.02% and
                no entry slippage, and fills only if price trades strictly
                through it. Exits stay taker. Hold limit is 120 minutes for 3m
                and 15m and 360 minutes for 60m.
  development : 22 Sep - 17 Nov 2026 (already inspected by earlier studies)
  holdout     : 28 Jul - 22 Sep 2026 (first used by entry_research today)
  selection   : best development expectancy among candidates with >= 40 trades
  acceptance  : in the holdout that candidate must have >= 40 trades, beat the
                3m market baseline's expectancy, and make money at both 0.02%
                and 0.05% slippage per taker leg. Otherwise nothing is promoted.
"""
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

from app.bot.backtest import Variant, _get, atr_series, resample, trend_cross_entries
from app.bot.exit_research import DAY, MINUTE, SYMBOLS, load, replay
from app.bot.risk_exits import with_structure
from app.bot.strategy import Candle, Signal

MAKER = .0002
CANDIDATES = ((3, False, 120), (3, True, 120), (15, False, 120), (15, True, 120),
              (60, False, 360), (60, True, 360))
DEV_END = datetime(2026, 11, 17, tzinfo=timezone.utc)
HOLDOUT_END = datetime(2026, 9, 22, tzinfo=timezone.utc)


def name(minutes, limit, hold):
    return f"{minutes}m {'limit' if limit else 'market'} ({hold // 60}h hold)"


def cross_signals(symbol: str, rows: list[tuple], minutes: int) -> dict:
    """{entry time: (side, atr, structure stop, target limit)}, known at entry time."""
    bars, hours = resample(rows, minutes), resample(rows, 60)
    atr = atr_series(bars)
    variant = Variant(stop_loss_atr=1, min_stop_loss_percent=.4)
    out, h = {}, -1
    for i, side, _, _ in trend_cross_entries(bars, hours, minutes, variant):
        t = bars[i][0] + minutes*MINUTE
        while h+1 < len(hours) and hours[h+1][0] + 60*MINUTE <= t:
            h += 1
        if h < 19 or atr[i] is None:
            continue
        signal = Signal(symbol, side, bars[i][4], atr[i], 50, 0, 0, bars[i][0])
        signal = with_structure(signal, [Candle(*b) for b in bars[max(0, i-4):i+1]],
                                [Candle(*b) for b in hours[h-19:h+1]])
        if signal.structure_stop is not None and signal.target_limit is not None:
            out[t] = (1 if side == 'Buy' else -1), signal.atr, signal.structure_stop, signal.target_limit
    return out


def run_period(label: str, end: datetime, cache: Path) -> list[dict]:
    results = []
    end_ms = int(end.timestamp()*1000)
    for batch_end in (end_ms-28*DAY, end_ms):
        start = batch_end-28*DAY
        with ThreadPoolExecutor(max_workers=5) as pool:
            raw = dict(zip(SYMBOLS, pool.map(lambda s: load(s, start, batch_end, cache, 7), SYMBOLS)))
        signals = {m: {s: cross_signals(s, list(d['rows'].values()), m) for s, d in raw.items()}
                   for m in sorted({c[0] for c in CANDIDATES})}
        for a in (start, start+14*DAY):
            for minutes, limit, hold in CANDIDATES:
                data = {s: dict(d, risk_reward=signals[minutes][s]) for s, d in raw.items()}
                for slip in (.0002, .0005):
                    row = dict(period=label, candidate=name(minutes, limit, hold), minutes=minutes,
                               limit_entry=limit, max_hold_minutes=hold, slippage_per_leg=slip,
                               start_utc=datetime.fromtimestamp(a/1000, timezone.utc).date().isoformat(),
                               **replay(data, a, a+14*DAY, 'cross_risk_reward_v1', slip,
                                        max_hold_minutes=hold,
                                        limit_wait_minutes=minutes if limit else 0,
                                        entry_fee=MAKER if limit else .00055))
                    results.append(row)
                    print(json.dumps(row), flush=True)
    return results


def totals(rows, period, slip):
    out = {}
    for c in CANDIDATES:
        n = name(*c)
        part = [r for r in rows if r['period'] == period and r['candidate'] == n and r['slippage_per_leg'] == slip]
        trades, net = sum(r['trades'] for r in part), sum(r['net'] for r in part)
        wins = sum(round(r['trades']*r['win_rate']/100) for r in part)
        out[n] = dict(trades=trades, net=round(net, 2), win_rate=round(100*wins/trades, 1) if trades else 0,
                      expectancy=round(net/trades, 4) if trades else 0,
                      fortnights_positive=sum(r['net'] > 0 for r in part),
                      unfilled_limits=sum(r.get('unfilled_limits', 0) for r in part))
    return out


def decide(summary):
    dev = summary['development@0.0002']
    eligible = {n: r for n, r in dev.items() if r['trades'] >= 40}
    chosen = max(eligible, key=lambda n: eligible[n]['expectancy'])
    base, stress = summary['holdout@0.0002'], summary['holdout@0.0005']
    baseline = base[name(*CANDIDATES[0])]['expectancy']
    passed = (base[chosen]['trades'] >= 40 and base[chosen]['expectancy'] > baseline
              and base[chosen]['net'] > 0 and stress[chosen]['net'] > 0)
    return dict(selected_on_development=chosen, passed_holdout=passed)


def main():
    if int(DEV_END.timestamp()) > int(_get('/v5/market/time', {})['timeSecond']):
        raise ValueError('Research end must be in the past')
    cache = Path('/tmp/sm7x-exit-research')
    cache.mkdir(parents=True, exist_ok=True)
    rows = run_period('development', DEV_END, cache) + run_period('holdout', HOLDOUT_END, cache)
    summary = {f'{p}@{s}': totals(rows, p, s) for p in ('development', 'holdout') for s in (.0002, .0005)}
    decision = decide(summary)
    print(json.dumps(dict(summary=summary, decision=decision), indent=2))
    Path('../reports/maker-research.json').write_text(
        json.dumps(dict(symbols=SYMBOLS, maker_fee=MAKER, taker_fee=.00055, decision=decision,
                        summary=summary, results=rows), indent=2)+'\n')


if __name__ == '__main__':
    main()
