"""Multi-day trend strategies on large-cap perpetuals. Research only: no orders, no live settings.

Rules were fixed before reading any results:
- Bybit mainnet USDT perpetual 4h candles + funding history (public data).
- Signal on a closed 4h candle, fill at the next candle open.
- Costs per side: 0.055% taker fee + slippage (0.02% base, 0.05% stress). Funding is paid/received
  on every settlement the position is held through.
- Each trade risks $100: notional = 100 / (2 x ATR14 / price), capped at $30,000.
- Hard stop at 2 x ATR14 from entry (except tsmom, which only exits on signal change).
  Stops fill at the stop price, or at the open if the candle gaps through, plus slippage.
- Development: 2021-01-01..2024-12-31. Holdout: 2025-01-01..end of data. No parameter search.

Run from backend: .venv/bin/python -m app.bot.major_trend_research [cache_dir]
"""
import json
import sys
import time
import urllib.parse
import urllib.request
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

SYMBOLS = ['BTCUSDT', 'ETHUSDT', 'SOLUSDT', 'XRPUSDT', 'LTCUSDT', 'LINKUSDT']
H4 = 4 * 3600_000
DAY = 24 * 3600_000
START = int(datetime(2020, 6, 1, tzinfo=timezone.utc).timestamp() * 1000)  # warmup before 2021
DEV_END = int(datetime(2025, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)
REPORT_START = int(datetime(2021, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)
FEE = .00055
RISK = 100.
MAX_NOTIONAL = 30000.
STOP_ATR = 2.


def get(path, params):
    url = 'https://api.bybit.com' + path + '?' + urllib.parse.urlencode(params)
    for attempt in range(5):
        try:
            with urllib.request.urlopen(url, timeout=20) as response:
                body = json.load(response)
            if body['retCode'] == 0:
                return body['result']
        except OSError:
            pass
        time.sleep(1 + attempt)
    raise RuntimeError(f'request failed: {url}')


def load(symbol, cache):
    path = cache / f'{symbol}-4h-funding.json'
    if path.exists():
        return json.loads(path.read_text())
    bars, end = {}, int(time.time() * 1000)
    while end > START:
        rows = get('/v5/market/kline', dict(category='linear', symbol=symbol, interval=240, end=end, limit=1000))['list']
        if not rows:
            break
        for r in rows:
            bars[int(r[0])] = [int(r[0])] + [float(x) for x in r[1:5]]
        end = min(bars) - 1
        time.sleep(.12)
    funding, end = {}, int(time.time() * 1000)
    while end > START:
        rows = get('/v5/market/funding/history', dict(category='linear', symbol=symbol, endTime=end, limit=200))['list']
        if not rows:
            break
        for r in rows:
            funding[int(r['fundingRateTimestamp'])] = float(r['fundingRate'])
        end = min(funding) - 1
        time.sleep(.12)
    now = int(time.time() * 1000)
    data = dict(bars=[bars[t] for t in sorted(bars) if t + H4 <= now and t >= START],
                funding=sorted(funding.items()))
    path.write_text(json.dumps(data))
    return data


def ema(values, period):
    out, k, value = [], 2 / (period + 1), None
    for i, v in enumerate(values):
        if i + 1 < period:
            out.append(None)
            continue
        value = sum(values[i + 1 - period:i + 1]) / period if value is None else value + k * (v - value)
        out.append(value)
    return out


def atr(bars, period=14):
    trs = [bars[0][2] - bars[0][3]] + [max(b[2] - b[3], abs(b[2] - p[4]), abs(b[3] - p[4]))
                                       for p, b in zip(bars, bars[1:])]
    out, value = [], None
    for i, tr in enumerate(trs):
        if i + 1 < period:
            out.append(None)
            continue
        value = sum(trs[:period]) / period if value is None else (value * (period - 1) + tr) / period
        out.append(value)
    return out


def adx(bars, period=14):
    out = [None] * len(bars)
    trs, pdm, ndm = [], [], []
    for p, b in zip(bars, bars[1:]):
        up, down = b[2] - p[2], p[3] - b[3]
        pdm.append(up if up > down and up > 0 else 0.)
        ndm.append(down if down > up and down > 0 else 0.)
        trs.append(max(b[2] - b[3], abs(b[2] - p[4]), abs(b[3] - p[4])))
    s_tr = s_p = s_n = None
    dxs, value = [], None
    for i in range(len(trs)):
        if i + 1 < period:
            continue
        if s_tr is None:
            s_tr, s_p, s_n = sum(trs[:period]), sum(pdm[:period]), sum(ndm[:period])
        else:
            s_tr = s_tr - s_tr / period + trs[i]
            s_p = s_p - s_p / period + pdm[i]
            s_n = s_n - s_n / period + ndm[i]
        if not s_tr:
            continue
        pdi, ndi = 100 * s_p / s_tr, 100 * s_n / s_tr
        dxs.append(100 * abs(pdi - ndi) / (pdi + ndi) if pdi + ndi else 0.)
        if len(dxs) == period:
            value = sum(dxs) / period
        elif len(dxs) > period:
            value = (value * (period - 1) + dxs[-1]) / period
        out[i + 1] = value
    return out


def supertrend(bars, period=10, mult=3.):
    a = atr(bars, period)
    direction, upper, lower, out = 1, None, None, []
    for i, b in enumerate(bars):
        if a[i] is None:
            out.append(None)
            continue
        mid = (b[2] + b[3]) / 2
        up, lo = mid + mult * a[i], mid - mult * a[i]
        prev_close = bars[i - 1][4]
        upper = up if upper is None or up < upper or prev_close > upper else upper
        lower = lo if lower is None or lo > lower or prev_close < lower else lower
        if direction == 1 and b[4] < lower:
            direction = -1
        elif direction == -1 and b[4] > upper:
            direction = 1
        out.append(direction)
    return out


def daily_closes(bars):
    """Close of each complete UTC day, indexed by the 4h bar that ends the day."""
    marks = {}
    for i, b in enumerate(bars):
        if (b[0] + H4) % DAY == 0:
            marks[i] = b[4]
    return marks


def signals(name, bars):
    """Per closed bar: desired position (+1, -1, 0) or None for 'no change'.
    Returns (entry_side, exit_flag) per bar."""
    closes = [b[4] for b in bars]
    e200 = ema(closes, 200)
    n = len(bars)
    entry, exit_long, exit_short = [0] * n, [False] * n, [False] * n
    if name == 'donchian':
        for i in range(55, n):
            hi55 = max(b[2] for b in bars[i - 55:i])
            lo55 = min(b[3] for b in bars[i - 55:i])
            hi20 = max(b[2] for b in bars[i - 20:i])
            lo20 = min(b[3] for b in bars[i - 20:i])
            if e200[i] is not None:
                if closes[i] > hi55 and closes[i] > e200[i]:
                    entry[i] = 1
                elif closes[i] < lo55 and closes[i] < e200[i]:
                    entry[i] = -1
            exit_long[i] = closes[i] < lo20
            exit_short[i] = closes[i] > hi20
    elif name == 'supertrend':
        st = supertrend(bars)
        for i in range(1, n):
            if st[i] is None or st[i - 1] is None or e200[i] is None:
                continue
            flipped = st[i] != st[i - 1]
            if flipped and st[i] == 1 and closes[i] > e200[i]:
                entry[i] = 1
            elif flipped and st[i] == -1 and closes[i] < e200[i]:
                entry[i] = -1
            exit_long[i] = st[i] == -1
            exit_short[i] = st[i] == 1
    elif name == 'ema_cross':
        e20, e50, ax = ema(closes, 20), ema(closes, 50), adx(bars)
        for i in range(1, n):
            if None in (e20[i], e50[i], e20[i - 1], e50[i - 1]):
                continue
            up = e20[i] > e50[i] and e20[i - 1] <= e50[i - 1]
            down = e20[i] < e50[i] and e20[i - 1] >= e50[i - 1]
            if ax[i] is not None and ax[i] > 20:
                entry[i] = 1 if up else -1 if down else 0
            exit_long[i] = e20[i] < e50[i]
            exit_short[i] = e20[i] > e50[i]
    elif name == 'tsmom':
        marks = daily_closes(bars)
        days = sorted(marks)
        state = 0
        for k, i in enumerate(days):
            if k < 120:
                continue
            votes = sum(1 if marks[i] > marks[days[k - lb]] else -1 for lb in (20, 60, 120))
            new = 1 if votes > 0 else -1
            if new != state:
                entry[i] = new
            exit_long[i] = new == -1
            exit_short[i] = new == 1
            state = new
    return entry, exit_long, exit_short


EXIT_MODES = {
    'base': 'hard stop 2 ATR, close on signal flip',
    'tp_1r': 'base + take full profit at +1R',
    'tp_1r_no_stop': 'take profit at +1R, NO stop: a loser runs until the signal flips',
    'breakeven_1r': 'base + after +1R move stop to entry (fees covered)',
    'trail_3atr': 'base + after +1R trail stop 3 ATR behind best price',
    'trail_2atr': 'base + after +1R trail stop 2 ATR behind best price',
    'half_at_1r': 'base + close 50% at +1R, stop to entry on the rest',
}


def simulate(name, data, slip, long_only, mode='base', take_pct=None, half_pct=None, be_on_half=False):
    """Adverse intrabar order: the stop is checked before any profit level in the same candle.
    Trailing/breakeven levels move after the candle closes, so they apply from the next candle.
    take_pct closes the whole position, half_pct half of it, once price moves that % in favour."""
    bars = data['bars']
    funding = data['funding']
    entry, exit_long, exit_short = signals(name, bars)
    a = atr(bars)
    trades, pos = [], None
    f_index = 0
    for i in range(len(bars) - 1):
        bar = bars[i]
        if pos:
            side = pos['side']
            while f_index < len(funding) and funding[f_index][0] < bar[0]:
                f_index += 1
            j = f_index
            while j < len(funding) and funding[j][0] < bar[0] + H4:
                pos['funding'] -= side * funding[j][1] * pos['qty'] * bar[1]
                j += 1
            stop = pos['stop']
            if stop is not None and (bar[3] <= stop if side == 1 else bar[2] >= stop):
                fill = min(bar[1], stop) if side == 1 else max(bar[1], stop)
                close(pos, pos['qty'], fill, bar[0], 'stop', slip, trades)
                pos = None
            elif take_pct or half_pct:
                level = pos['raw_entry'] * (1 + side * (take_pct or half_pct) / 100)
                if bar[2] >= level if side == 1 else bar[3] <= level:
                    fill = max(bar[1], level) if side == 1 else min(bar[1], level)
                    if take_pct:
                        close(pos, pos['qty'], fill, bar[0], 'take_profit_pct', slip, trades)
                        pos = None
                    elif not pos.get('pct_scaled'):
                        close(pos, pos['qty'] / 2, fill, bar[0], 'partial_pct', slip, trades, final=False)
                        pos['pct_scaled'] = True
                        if be_on_half:  # the rest cannot turn into a loss: breakeven from the next candle
                            be = pos['entry'] * (1 + side * (2 * FEE + 2 * slip))
                            pos['stop'] = be if side * (be - pos['stop']) > 0 else pos['stop']
            if pos:
                one_r = pos['raw_entry'] + side * pos['unit_r']
                reached = bar[2] >= one_r if side == 1 else bar[3] <= one_r
                if reached and mode in ('tp_1r', 'tp_1r_no_stop'):
                    fill = max(bar[1], one_r) if side == 1 else min(bar[1], one_r)
                    close(pos, pos['qty'], fill, bar[0], 'take_profit', slip, trades)
                    pos = None
                elif reached and mode == 'half_at_1r' and not pos['scaled']:
                    fill = max(bar[1], one_r) if side == 1 else min(bar[1], one_r)
                    close(pos, pos['qty'] / 2, fill, bar[0], 'partial', slip, trades, final=False)
                    pos['scaled'] = True
                if pos:
                    pos['best'] = max(pos['best'], bar[2]) if side == 1 else min(pos['best'], bar[3])
                    in_profit_1r = side * (pos['best'] - pos['raw_entry']) >= pos['unit_r']
                    if in_profit_1r and mode in ('breakeven_1r', 'half_at_1r'):
                        be = pos['entry'] * (1 + side * (2 * FEE + 2 * slip))
                        pos['stop'] = be if side * (be - pos['stop']) > 0 else pos['stop']
                    if in_profit_1r and mode in ('trail_3atr', 'trail_2atr') and a[i]:
                        k = 3 if mode == 'trail_3atr' else 2
                        level = pos['best'] - side * k * a[i]
                        if side * (level - pos['stop']) > 0:
                            pos['stop'] = level
        nxt = bars[i + 1]
        if pos and ((pos['side'] == 1 and exit_long[i]) or (pos['side'] == -1 and exit_short[i])):
            close(pos, pos['qty'], nxt[1], nxt[0], 'signal', slip, trades)
            pos = None
        side = entry[i]
        if long_only and side == -1:
            side = 0
        if pos is None and side and a[i]:
            price = nxt[1]
            qty = min(RISK / (STOP_ATR * a[i]), MAX_NOTIONAL / price)
            no_stop = (name == 'tsmom' and mode == 'base') or mode == 'tp_1r_no_stop'
            pos = dict(side=side, qty=qty, entry=price * (1 + side * slip), raw_entry=price,
                       stop=None if no_stop else price - side * STOP_ATR * a[i],
                       unit_r=STOP_ATR * a[i], best=price, scaled=False, opened=nxt[0],
                       funding=0., realized=0., fees=0., risk=qty * STOP_ATR * a[i],
                       notional0=qty * price, stop_pct=STOP_ATR * a[i] / price)
    if pos:
        close(pos, pos['qty'], bars[-1][4], bars[-1][0], 'open_at_end', slip, trades)
    return trades


def close(pos, qty, price, t, reason, slip, trades, final=True):
    side = pos['side']
    fill = price * (1 - side * slip)
    fees = FEE * qty * (pos['entry'] + fill)
    pos['realized'] += side * (fill - pos['entry']) * qty - fees
    pos['fees'] += fees
    pos['qty'] -= qty
    if not final:
        return
    pnl = pos['realized'] + pos['funding']
    trades.append(dict(side=side, opened=pos['opened'], closed=t, reason=reason, pnl=pnl,
                       funding=pos['funding'], fees=pos['fees'], r=pnl / pos['risk'],
                       hold_h=(t - pos['opened']) / 3600_000,
                       notional=pos['notional0'], stop_pct=pos['stop_pct']))


def stats(trades):
    if not trades:
        return dict(trades=0)
    wins = [t['pnl'] for t in trades if t['pnl'] > 0]
    losses = [t['pnl'] for t in trades if t['pnl'] <= 0]
    equity = peak = dd = 0.
    for t in sorted(trades, key=lambda t: t['closed']):
        equity += t['pnl']
        peak = max(peak, equity)
        dd = max(dd, peak - equity)
    return dict(trades=len(trades), win_rate=round(100 * len(wins) / len(trades), 1),
                net=round(sum(t['pnl'] for t in trades), 0),
                avg_win=round(sum(wins) / len(wins), 1) if wins else 0.,
                avg_loss=round(sum(losses) / len(losses), 1) if losses else 0.,
                expectancy_r=round(sum(t['r'] for t in trades) / len(trades), 3),
                profit_factor=round(sum(wins) / -sum(losses), 2) if losses and sum(losses) else None,
                max_drawdown=round(dd, 0), avg_hold_days=round(sum(t['hold_h'] for t in trades) / len(trades) / 24, 1),
                funding=round(sum(t['funding'] for t in trades), 0),
                fees=round(sum(t['fees'] for t in trades), 0))


def main():
    cache = Path(sys.argv[1] if len(sys.argv) > 1 else '/tmp/sm7x-major-research')
    cache.mkdir(parents=True, exist_ok=True)
    data = {s: load(s, cache) for s in SYMBOLS}
    first = {s: datetime.fromtimestamp(d['bars'][0][0] / 1000, timezone.utc).date().isoformat() for s, d in data.items()}
    last = max(d['bars'][-1][0] for d in data.values())
    results = {}
    for name in ('donchian', 'supertrend', 'ema_cross', 'tsmom'):
        for long_only in (False, True):
            for mode in EXIT_MODES:
                for slip in (.0002, .0005):
                    label = f"{name}{'_long' if long_only else ''}/{mode}@{slip}"
                    all_trades = []
                    for s in SYMBOLS:
                        for t in simulate(name, data[s], slip, long_only, mode):
                            if t['opened'] >= REPORT_START:
                                all_trades.append(dict(t, symbol=s))
                    dev = [t for t in all_trades if t['opened'] < DEV_END]
                    hold = [t for t in all_trades if t['opened'] >= DEV_END]
                    years = defaultdict(list)
                    for t in all_trades:
                        years[datetime.fromtimestamp(t['opened'] / 1000, timezone.utc).year].append(t)
                    results[label] = dict(dev=stats(dev), holdout=stats(hold),
                                          worst_trade=round(min((t['pnl'] for t in all_trades), default=0), 0),
                                          years={y: stats(v)['net'] for y, v in sorted(years.items())},
                                          holdout_by_symbol={s: stats([t for t in hold if t['symbol'] == s]).get('net')
                                                             for s in SYMBOLS})
    out = dict(symbols=SYMBOLS, first_bar=first, exit_modes=EXIT_MODES,
               last_bar=datetime.fromtimestamp(last / 1000, timezone.utc).isoformat(), results=results)
    Path('../reports/major-trend-research.json').write_text(json.dumps(out, indent=1))
    print(f'{len(results)} configurations written to reports/major-trend-research.json')


if __name__ == '__main__':
    main()
