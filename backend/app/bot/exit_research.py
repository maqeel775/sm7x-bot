"""Offline futures exit comparison. Public data only; never submits orders.

Run: .venv/bin/python -m app.bot.exit_research --end 2026-11-17
Two chronological 14-day windows, three warmup days, fixed candidates.
Minute OHLC cannot reveal tick order: evaluate both OHLC/OLHC paths and
choose the worse immediate marked outcome. This is a sensitivity model,
not an exact reconstruction or a guaranteed bound on strategy returns.
"""
import argparse
import copy
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from statistics import mean

from app.bot.backtest import (MINUTE, Variant, _get, atr_series, ema, history,
                              resample, trend_cross_entries)
from app.bot.strategy import net_profit_price, stop_loss_cost
from app.bot import risk_exits

DAY = 1440 * MINUTE
SYMBOLS = ("BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "ADAUSDT")
FEE = .00055
CANDIDATES = ("cross_tight_trail", "cross_fixed_1.5R", "cross_delayed_trail",
              "breakout_fixed_1.5R")


def load(symbol, start, end, cache, warmup_days=3):
    suffix = '' if warmup_days == 3 else f'-warmup{warmup_days}'
    path = cache / f"{symbol}-{start}-{end}{suffix}.json"
    if path.exists():
        raw = json.loads(path.read_text())
    else:
        rows = history(symbol, 1, start - warmup_days * DAY, end)
        funding, cursor = {}, end - 1
        while cursor >= start:
            batch = _get('/v5/market/funding/history', dict(category='linear',
                         symbol=symbol, startTime=start, endTime=cursor, limit=200))['list']
            if not batch:
                break
            funding.update({int(r['fundingRateTimestamp']): float(r['fundingRate']) for r in batch})
            cursor = min(int(r['fundingRateTimestamp']) for r in batch) - 1
        raw = dict(rows=rows, funding=funding)
        path.write_text(json.dumps(raw))
    rows = raw['rows']
    if [r[0] for r in rows] != list(range(start - warmup_days * DAY, end, MINUTE)):
        raise ValueError(f"Incomplete candles: {symbol}")
    rates = {int(k): v for k, v in raw['funding'].items()}
    times = sorted(rates)
    # Selected contracts settle at least every eight hours. Reject missing spans.
    if not times or max(b-a for a, b in zip([start] + times, times + [end])) > 8*60*MINUTE:
        raise ValueError(f"Incomplete funding history: {symbol}")
    hourly = resample(rows, 60)
    bars = resample(rows, 3)
    variant = Variant(stop_loss_atr=1, min_stop_loss_percent=.4)
    cross = {bars[i][0] + 3*MINUTE: (1 if side == 'Buy' else -1, abs(bars[i][4]-sl))
             for i, side, _, sl in trend_cross_entries(bars, hourly, 3, variant)}
    bars = resample(rows, 15)
    atr, trend = atr_series(bars), ema([b[4] for b in hourly], 50)
    breakout, h = {}, -1
    for i in range(20, len(bars)):
        t = bars[i][0] + 15*MINUTE
        while h+1 < len(hourly) and hourly[h+1][0]+60*MINUTE <= t:
            h += 1
        if h < 0 or trend[h] is None or atr[i] is None:
            continue
        close, channel = bars[i][4], bars[i-20:i]
        side = (1 if close > max(b[2] for b in channel) and hourly[h][4] > trend[h]
                else -1 if close < min(b[3] for b in channel) and hourly[h][4] < trend[h] else 0)
        if side:
            breakout[t] = side, max(atr[i], close*.004)
    print(f"Loaded {symbol}: {len(rows)} candles / {len(rates)} funding events", flush=True)
    return dict(rows={r[0]: r for r in rows}, rates=rates, cross=cross, breakout=breakout)


def walk_path(position, prices):
    """Prices transformed so a rise always favors the position. Handles gaps."""
    p = copy.copy(position)
    for index, x in enumerate(prices):
        if x <= p['stop']:
            return p, min(x, p['stop']) if index == 0 else p['stop']
        if p['target'] is not None and x >= p['target']:
            return p, p['target']
        if p['activation'] is not None and x >= p['activation']:
            p['active'] = True
        if p['active']:
            p['stop'] = max(p['stop'], x-p['distance'])
    return p, None


def minute_exit(p, bar, intrabar='adverse'):
    _, o, h, l, c, _ = bar
    paths = ((o, h, l, c), (o, l, h, c))
    results = [walk_path(p, [p['side']*x for x in path]) for path in paths]
    choose = min if intrabar == 'adverse' else max
    return choose(results, key=lambda r: (r[1] if r[1] is not None else p['side']*c, r[0]['stop']))


def replay(data, start, end, candidate, slip, intrabar='adverse',
           max_hold_minutes=120, breakout_cooldown_minutes=15,
           limit_wait_minutes=0, entry_fee=FEE, stop_min_percent=.4, stop_atr=1.,
           target_room=True, max_positions=2):
    """limit_wait_minutes > 0 enters with a resting limit at the signal close
    (maker, no entry slippage) that fills only if price later trades strictly
    through it before expiry; otherwise entry is at the next minute open."""
    if max_hold_minutes <= 0 or breakout_cooldown_minutes < 0 or limit_wait_minutes < 0:
        raise ValueError('Hold limit must be positive; cooldown and limit wait nonnegative')
    positions, pending, closed, cooldown = {}, {}, [], {}
    hold_minutes, time_exits, expired = [], 0, 0
    equity, peak, drawdown = 5000., 5000., 0.
    signal_key = ('risk_reward' if candidate == 'cross_risk_reward_v1' else
                  'breakout' if candidate.startswith('breakout') else 'cross')

    def open_position(signal, entry, t):
        side, risk = signal[:2]
        rr_plan = None
        if candidate == 'cross_risk_reward_v1':
            _, atr, anchor, limit = signal
            direction = 'Buy' if side == 1 else 'Sell'
            try:
                stop = risk_exits.structural_stop(direction, entry, atr, anchor, 1e-8,
                                                     stop_min_percent, stop_atr)
                policy = risk_exits.policy_snapshot(atr, stop, .15, .02)
                rr_plan = risk_exits.plan(direction, entry, FEE, 1e-8, policy)
            except ValueError:
                return None
            if target_room and not risk_exits.has_target_room(direction, rr_plan['target'], limit):
                return None
            risk = abs(entry-stop)
        qty = min(2.5/stop_loss_cost(entry, entry-side*risk, FEE, .15), 1250/entry)
        p = dict(side=side, entry=entry, qty=qty, stop=side*entry-risk,
                 target=None, activation=None, distance=0., active=False,
                 time=t, funding=0.)
        if rr_plan:
            p.update(target=side*rr_plan['target'], distance=rr_plan['distance'],
                     activation=side*rr_plan['activation'] if rr_plan['trail_enabled'] else None)
        elif candidate == 'cross_tight_trail':
            p['distance'] = entry*.0005
            lock = net_profit_price('Buy' if side == 1 else 'Sell', entry, FEE, .02, .02)
            p['activation'] = side*lock+p['distance']
        else:
            p['target'] = side*entry+1.5*risk
            if candidate == 'cross_delayed_trail':
                p['activation'], p['distance'] = side*entry+risk, .5*risk
        return p

    for t in range(start, end, MINUTE):
        for s, p in positions.items():
            d = data[s]
            p['funding'] -= p['side']*p['qty']*d['rows'][t][1]*d['rates'].get(t, 0)
        # Signals use only candles closed by t.
        for s in SYMBOLS:
            signals = data[s][signal_key]
            if (t not in signals or s in positions or s in pending
                    or len(positions)+len(pending) >= max_positions or t < cooldown.get(s, 0)):
                continue
            if limit_wait_minutes:
                pending[s] = dict(signal=signals[t], price=data[s]['rows'][t-MINUTE][4],
                                  expires=t+limit_wait_minutes*MINUTE)
            else:
                p = open_position(signals[t], data[s]['rows'][t][1]*(1+signals[t][0]*slip), t)
                if p:
                    positions[s] = p
        for s, order in list(pending.items()):
            _, _, high, low, _, _ = data[s]['rows'][t]
            side, price = order['signal'][0], order['price']
            # Strictly through the price: a touch alone does not prove a queue fill.
            if (side == 1 and low < price) or (side == -1 and high > price):
                del pending[s]
                p = open_position(order['signal'], price, t)
                if p:
                    positions[s] = p  # same-minute exits are then checked adversely
            elif t+MINUTE >= order['expires']:
                del pending[s]
                expired += 1
        for s, p in list(positions.items()):
            bar = data[s]['rows'][t]
            # Time barrier fires at the open, not after another minute's range.
            if t-p['time'] >= max_hold_minutes*MINUTE:
                x = p['side']*bar[1]
                time_exits += 1
            else:
                p, x = minute_exit(p, bar, intrabar)
            positions[s] = p
            if x is None and t == end-MINUTE:
                x = p['side']*bar[4]
            if x is None:
                continue
            price = p['side']*x*(1-p['side']*slip)
            pnl = p['qty']*(p['side']*(price-p['entry'])-FEE*price-entry_fee*p['entry'])+p['funding']
            closed.append(pnl)
            hold_minutes.append((t-p['time'])/MINUTE)
            equity += pnl
            del positions[s]
            cooldown[s] = t+breakout_cooldown_minutes*MINUTE if candidate.startswith('breakout') else t+MINUTE
        marked = equity + sum(p['qty']*(p['side']*(data[s]['rows'][t][4]-p['entry'])
                             - entry_fee*p['entry']-FEE*data[s]['rows'][t][4])+p['funding']
                             for s, p in positions.items())
        peak, drawdown = max(peak, marked), max(drawdown, peak-marked)
    wins, losses = [x for x in closed if x>0], [x for x in closed if x<=0]
    result = dict(trades=len(closed), win_rate=round(100*len(wins)/len(closed), 2) if closed else 0,
                  net=round(sum(closed), 4), avg_win=round(mean(wins), 4) if wins else 0,
                  avg_loss=round(mean(losses), 4) if losses else 0,
                  profit_factor=round(sum(wins)/-sum(losses), 3) if sum(losses) else None,
                  max_marked_drawdown=round(drawdown, 4), time_exits=time_exits,
                  avg_hold_minutes=round(mean(hold_minutes), 2) if hold_minutes else 0,
                  expectancy=round(mean(closed), 4) if closed else 0)
    if limit_wait_minutes:
        result['unfilled_limits'] = expired
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--end', default='2026-11-17')
    parser.add_argument('--cache', type=Path, default=Path('/tmp/sm7x-exit-research'))
    parser.add_argument('--output', type=Path, default=Path('../reports/exit-research.json'))
    args = parser.parse_args()
    end = int(datetime.fromisoformat(args.end).replace(tzinfo=timezone.utc).timestamp()*1000)
    if end > int(_get('/v5/market/time', {})['timeSecond'])*1000:
        raise ValueError('End must be in the past')
    start = end-28*DAY
    args.cache.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=5) as pool:
        data = dict(zip(SYMBOLS, pool.map(lambda s: load(s, start, end, args.cache), SYMBOLS)))
    results = []
    for label, a, b in [('development', start, start+14*DAY), ('holdout', start+14*DAY, end)]:
        for slip in (.0002, .0005):
            for candidate in CANDIDATES:
                row = dict(window=label, intrabar='adverse', start_utc=datetime.fromtimestamp(a/1000, timezone.utc).isoformat(),
                           end_utc=datetime.fromtimestamp(b/1000, timezone.utc).isoformat(),
                           slippage_per_leg=slip, candidate=candidate, **replay(data, a, b, candidate, slip))
                results.append(row)
                print(json.dumps(row), flush=True)
    # Do not mistake an adverse OHLC sequencing assumption for an exact result.
    for candidate in CANDIDATES:
        row = dict(window='holdout', intrabar='favorable',
                   start_utc=datetime.fromtimestamp((start+14*DAY)/1000, timezone.utc).isoformat(),
                   end_utc=datetime.fromtimestamp(end/1000, timezone.utc).isoformat(),
                   slippage_per_leg=.0002, candidate=candidate,
                   **replay(data, start+14*DAY, end, candidate, .0002, 'favorable'))
        results.append(row)
        print(json.dumps(row), flush=True)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(dict(symbols=SYMBOLS, fee_per_leg=FEE, risk_usdt=2.5,
                                         notional_cap=1250, results=results), indent=2)+'\n')


if __name__ == '__main__':
    main()
