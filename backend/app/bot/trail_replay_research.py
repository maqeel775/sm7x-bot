"""Replay the main strategy's real Bybit Demo entries with other trailing rules. Research only.

Each closed risk_reward_v2 trade keeps its real entry (time, price, side, quantity, stop and
saved exit policy). Only the exit rule changes. Prices are Bybit mainnet 1-minute candles
(Demo trades on mainnet prices; entries are checked against the candle range).

Inside a candle the path is open -> high -> low -> close for a falling candle and
open -> low -> high -> close otherwise; stops, trailing triggers and targets are hit in path
order. Market exits (stop, trail, TP, time limit) pay 0.02% slippage. Entry fee is the maker
rate (PostOnly limit entries), exits pay the trade's taker rate. Funding is ignored.
Time limit: 120 minutes from entry; a position in net profit keeps trailing (live setting).

Run from backend:
  .venv/bin/python -m app.bot.trail_replay_research trades.json cache_dir
"""
import json
import sys
import time
import urllib.parse
import urllib.request
from collections import defaultdict
from pathlib import Path

from app.bot import risk_exits

MINUTE = 60_000
MAKER_FEE = .0002
SLIP = .0002
HOLD_MS = 120 * MINUTE
MAX_REPLAY_MS = 24 * 60 * MINUTE

VARIANTS = {
    'current': lambda p: p,
    'no_early_trail': lambda p: {k: v for k, v in p.items() if k not in ('trail_gap_cap_percent', 'trail_lock_percent')},
    'activate_0.5R': lambda p: {**p, 'activation_risk': .5},
    'activate_1R': lambda p: {**p, 'activation_risk': 1.},
    'no_early_activate_0.5R': lambda p: {**{k: v for k, v in p.items()
                                            if k not in ('trail_gap_cap_percent', 'trail_lock_percent')},
                                         'activation_risk': .5},
    'no_trailing': None,  # fixed 1R target and stop, time limit only
}


def get(path, params):
    url = 'https://api.bybit.com' + path + '?' + urllib.parse.urlencode(params)
    for attempt in range(5):
        try:
            with urllib.request.urlopen(url, timeout=20) as r:
                body = json.load(r)
            if body['retCode'] == 0:
                return body['result']
        except OSError:
            pass
        time.sleep(1 + attempt)
    raise RuntimeError(url)


def minutes(symbol, start, end, cache):
    path = cache / f'{symbol}-{start}-{end}.json'
    if path.exists():
        return {int(k): v for k, v in json.loads(path.read_text()).items()}
    bars, cursor = {}, end
    while cursor > start:
        rows = get('/v5/market/kline', dict(category='linear', symbol=symbol, interval=1, end=cursor, limit=1000))['list']
        if not rows:
            break
        for r in rows:
            bars[int(r[0])] = [float(x) for x in r[1:5]]
        cursor = min(bars) - 1
        time.sleep(.1)
    path.write_text(json.dumps(bars))
    return bars


def ticks():
    out, cursor = {}, None
    while True:
        params = dict(category='linear', limit=1000)
        if cursor:
            params['cursor'] = cursor
        res = get('/v5/market/instruments-info', params)
        for row in res['list']:
            out[row['symbol']] = float(row['priceFilter']['tickSize'])
        cursor = res.get('nextPageCursor')
        if not cursor:
            return out


def path_points(o, h, l, c):
    return [o, h, l, c] if c < o else [o, l, h, c]


def replay(trade, bars, tick, variant):
    side, entry, qty, fee = trade['side'], trade['entry'], trade['qty'], trade['fee']
    sign = 1 if side == 'Buy' else -1
    policy = trade['policy']
    stop = policy['initial_stop']
    if variant is None:
        plan = risk_exits.plan(side, entry, fee, tick, policy)
        trailing = False
    else:
        policy = VARIANTS[variant](policy)
        plan = risk_exits.plan(side, entry, fee, tick, policy)
        trailing = plan['trail_enabled']
    target, steps = plan['target'], 0
    max_steps = policy.get('tp_trail_steps', 3) if trailing else 0
    best = None
    first = trade['opened_ms'] // MINUTE * MINUTE + MINUTE  # first complete minute after the fill

    def finish(price, reason, t):
        fill = price * (1 - sign * SLIP)
        pnl = sign * (fill - entry) * qty - qty * (MAKER_FEE * entry + fee * fill)
        return dict(pnl=pnl, reason=reason, minutes=(t - trade['opened_ms']) / MINUTE, exit=fill)

    for t in range(first, trade['opened_ms'] + MAX_REPLAY_MS, MINUTE):
        bar = bars.get(t)
        if bar is None:
            continue
        o, h, l, c = bar
        if t - trade['opened_ms'] >= HOLD_MS:
            net = sign * (o - entry) * qty - qty * fee * (entry + o)
            if not (trailing and net > 0):
                return finish(o, 'time_limit', t)
        points = path_points(o, h, l, c)
        price = points[0]
        # A gap at the open beyond a level fills at the open.
        for q in points[1:]:
            if sign * (q - price) >= 0:  # moving in favour
                if sign * (q - target) >= 0:
                    if trailing and steps < max_steps:
                        steps += 1
                        target = risk_exits.plan(side, entry, fee, tick, policy, steps)['target']
                    else:
                        level = target if sign * (price - target) < 0 else price
                        return finish(level, 'take_profit', t)
                if trailing:
                    if best is None and sign * (q - plan['activation']) >= 0:
                        best = q
                    elif best is not None and sign * (q - best) > 0:
                        best = q
            else:  # moving against
                if best is not None:
                    trigger = best - sign * plan['distance']
                    if sign * (q - trigger) <= 0:
                        level = trigger if sign * (price - trigger) > 0 else price
                        return finish(level, 'trailing_stop', t)
                if sign * (q - stop) <= 0:
                    level = stop if sign * (price - stop) > 0 else price
                    return finish(level, 'stop_loss', t)
            price = q
    return None


def summary(rows):
    pnls = [r['pnl'] for r in rows]
    wins = [p for p in pnls if p > 0]
    losses = [p for p in pnls if p <= 0]
    reasons = defaultdict(lambda: [0, 0.])
    for r in rows:
        reasons[r['reason']][0] += 1
        reasons[r['reason']][1] += r['pnl']
    return dict(trades=len(rows), net=round(sum(pnls), 2), win_rate=round(100 * len(wins) / len(rows), 1),
                avg_win=round(sum(wins) / len(wins), 2) if wins else 0,
                avg_loss=round(sum(losses) / len(losses), 2) if losses else 0,
                avg_minutes=round(sum(r['minutes'] for r in rows) / len(rows), 1),
                by_reason={k: dict(n=v[0], net=round(v[1], 2)) for k, v in sorted(reasons.items())})


def main():
    trades = json.loads(Path(sys.argv[1]).read_text())
    cache = Path(sys.argv[2])
    cache.mkdir(parents=True, exist_ok=True)
    tick = ticks()
    by_symbol = defaultdict(list)
    for t in trades:
        by_symbol[t['symbol']].append(t)
    bars = {}
    for symbol, rows in by_symbol.items():
        start = min(t['opened_ms'] for t in rows) // MINUTE * MINUTE - MINUTE
        end = max(t['opened_ms'] for t in rows) + MAX_REPLAY_MS
        bars[symbol] = minutes(symbol, start, end, cache)
        print('loaded', symbol, len(bars[symbol]), flush=True)
    usable, rejected = [], defaultdict(int)
    for t in trades:
        if t['symbol'] not in tick:
            rejected['no_mainnet_symbol'] += 1
            continue
        bar = bars[t['symbol']].get(t['opened_ms'] // MINUTE * MINUTE)
        if not bar or not bar[2] * .999 <= t['entry'] <= bar[1] * 1.001:
            rejected['entry_outside_mainnet_candle'] += 1
            continue
        usable.append(t)
    results = {}
    for variant in VARIANTS:
        rows = []
        for t in usable:
            r = replay(t, bars[t['symbol']], tick[t['symbol']], None if variant == 'no_trailing' else variant)
            if r:
                rows.append(dict(r, id=t['id'], day=time.strftime('%Y-%m-%d', time.gmtime(t['opened_ms'] / 1000))))
        results[variant] = dict(all=summary(rows),
                                by_day={d: summary([r for r in rows if r['day'] == d])['net']
                                        for d in sorted({r['day'] for r in rows})},
                                ids=[r['id'] for r in rows])
    replayed = set(results['current']['ids'])
    actual = [t for t in usable if t['id'] in replayed]
    real = dict(trades=len(actual), net=round(sum(t['pnl'] for t in actual), 2),
                win_rate=round(100 * sum(t['pnl'] > 0 for t in actual) / len(actual), 1),
                avg_win=round(sum(t['pnl'] for t in actual if t['pnl'] > 0) / max(1, sum(t['pnl'] > 0 for t in actual)), 2),
                avg_loss=round(sum(t['pnl'] for t in actual if t['pnl'] <= 0) / max(1, sum(t['pnl'] <= 0 for t in actual)), 2))
    sim = {i: None for i in replayed}
    current_rows = []
    for t in actual:
        r = replay(t, bars[t['symbol']], tick[t['symbol']], 'current')
        current_rows.append((t, r))
    same_reason = sum(1 for t, r in current_rows if r['reason'] == t['reason'])
    out = dict(input_trades=len(trades), usable=len(usable), rejected=dict(rejected), actual=real,
               validation=dict(same_exit_reason=same_reason, of=len(current_rows),
                               mean_abs_pnl_error=round(sum(abs(r['pnl'] - t['pnl']) for t, r in current_rows) / len(current_rows), 2)),
               results={k: {**v, 'ids': len(v['ids'])} for k, v in results.items()})
    Path('../reports/bybit-trail-replay.json').write_text(json.dumps(out, indent=1))
    print(json.dumps(out, indent=1))


if __name__ == '__main__':
    main()
