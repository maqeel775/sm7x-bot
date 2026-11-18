"""funding_fade from signal_research, unchanged, on the bot's 50-symbol universe.

Run from backend: .venv/bin/python -m app.bot.funding_universe_research
Public data only; never submits orders.

Pre-registered before any result was read (18 November 2026): the rule, exits,
risk, two-position cap, periods and acceptance test are exactly those in
signal_research.py. Only the universe changes: today's top 50 USDT perpetuals
by 24h turnover (the bot's live universe), keeping symbols with complete
minute candles and funding history in a batch. When more signals arrive at once
than free slots, higher-turnover symbols go first, as in the live bot.

Known bias: choosing symbols by today's turnover favors coins that survived and
stayed liquid. That can flatter results, so a pass here still needs a forward
testnet run before any live use.
"""
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

from app.bot import exit_research
from app.bot.backtest import _get, top_pairs
from app.bot.exit_research import DAY, load, replay
from app.bot.signal_research import DEV_END, HOLD, HOLDOUT_END, funding_signals, hourly_context

UNIVERSE = 50


def run_period(label, end, cache, universe):
    results, used = [], {}
    end_ms = int(end.timestamp()*1000)
    for batch_end in (end_ms-28*DAY, end_ms):
        start = batch_end-28*DAY
        def fetch(symbol):
            try:
                d = load(symbol, start, batch_end, cache, 7)
            except (ValueError, RuntimeError) as error:
                print(f"skip {symbol}: {error}", flush=True)
                return symbol, None
            found = funding_signals(d['rates'], hourly_context(list(d['rows'].values())))
            print(f"{label} {symbol}: {len(found)} signals", flush=True)
            return symbol, dict(rows=d['rows'], rates=d['rates'], breakout=found, cross={})

        with ThreadPoolExecutor(max_workers=5) as pool:
            raw = {s: d for s, d in pool.map(fetch, universe) if d is not None}
        symbols = tuple(s for s in universe if s in raw)  # turnover order = entry priority
        used[datetime.fromtimestamp(start/1000, timezone.utc).date().isoformat()] = list(symbols)
        exit_research.SYMBOLS = symbols
        for a in (start, start+14*DAY):
            for slip in (.0002, .0005):
                row = dict(period=label, idea='funding_fade_50', slippage_per_leg=slip, symbols=len(symbols),
                           start_utc=datetime.fromtimestamp(a/1000, timezone.utc).date().isoformat(),
                           **replay(raw, a, a+14*DAY, 'breakout_fixed_1.5R', slip, max_hold_minutes=HOLD))
                results.append(row)
                print(json.dumps(row), flush=True)
        del raw
    return results, used


def totals(rows, period, slip):
    part = [r for r in rows if r['period'] == period and r['slippage_per_leg'] == slip]
    trades, net = sum(r['trades'] for r in part), sum(r['net'] for r in part)
    wins = sum(round(r['trades']*r['win_rate']/100) for r in part)
    return dict(trades=trades, net=round(net, 2), win_rate=round(100*wins/trades, 1) if trades else 0,
                expectancy=round(net/trades, 4) if trades else 0,
                fortnights_positive=sum(r['net'] > 0 for r in part),
                worst_fortnight=round(min(r['net'] for r in part), 2) if part else 0,
                max_drawdown=round(max(r['max_marked_drawdown'] for r in part), 2) if part else 0)


def main():
    if int(DEV_END.timestamp()) > int(_get('/v5/market/time', {})['timeSecond']):
        raise ValueError('Research end must be in the past')
    cache = Path('/tmp/sm7x-exit-research')
    cache.mkdir(parents=True, exist_ok=True)
    universe = [s for s, _ in top_pairs(UNIVERSE)]
    print('universe', universe, flush=True)
    dev, dev_used = run_period('development', DEV_END, cache, universe)
    hold, hold_used = run_period('holdout', HOLDOUT_END, cache, universe)
    rows = dev + hold
    summary = {f'{p}@{s}': totals(rows, p, s) for p in ('development', 'holdout') for s in (.0002, .0005)}
    passed = all(v['net'] > 0 and v['trades'] >= 20 for v in summary.values())
    print(json.dumps(dict(summary=summary, passed=passed), indent=2))
    Path('../reports/funding-universe-research.json').write_text(json.dumps(dict(
        universe=universe, symbols_used={**dev_used, **hold_used}, hold_minutes=HOLD,
        passed=passed, summary=summary, results=rows), indent=2)+'\n')


if __name__ == '__main__':
    main()
