"""Trend 4h exit research (2026-11-30): live entry rules, different stop/exit rules, Bybit 1h bars.

Run from backend/:  .venv/bin/python -m app.bot.trend_exit_research [cache-folder]
Downloads Bybit public 4h and 1h klines for trend.SYMBOLS from 2024-03-01 into the cache folder,
prints one line per exit rule and writes reports/trend-exit-research.json.

Entry: Supertrend(10,3) flip on a closed 4h candle on the EMA200 side (live trend.read rules),
filled at the next 4h open plus slippage. Size: RISK / stop distance, notional capped at 300 x RISK
(0.25% risk, 5% margin x 15 leverage). Positions are managed on 1h bars; inside a bar the stop is
checked before any profit level (pessimistic). Funding is ignored. with_slots() applies the
live limit of 4 trend positions per exchange.
"""
import json
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from app.bot import trend

FEE, SLIP, RISK = .00055, .0005, 100.
H1, H4 = 3600_000, 4 * 3600_000
TEST_START = 1717200000000   # 2024-06-01
SPLIT = 1764547200000        # 2025-12-01: last 12 months reported separately
DATA_START = 1709251200000  # 2024-03-01, EMA200 warmup before TEST_START
cache = Path('/tmp/sm7x-trend-exit-research')


def get(params):
    url = 'https://api.bybit.com/v5/market/kline?' + urllib.parse.urlencode(params)
    for attempt in range(5):
        try:
            with urllib.request.urlopen(url, timeout=20) as response:
                body = json.load(response)
            if body['retCode'] == 0:
                return body['result']['list']
        except OSError:
            pass
        time.sleep(1 + attempt)
    raise RuntimeError(f'request failed: {url}')


def download(symbol, interval):
    path = cache / f'{symbol}-{interval}.json'
    if path.exists():
        return
    bars, end = {}, int(time.time() * 1000)
    while end > DATA_START:
        rows = get(dict(category='linear', symbol=symbol, interval=interval, end=end, limit=1000))
        if not rows:
            break
        for r in rows:
            bars[int(r[0])] = [int(r[0])] + [float(x) for x in r[1:5]]
        end = min(bars) - 1
        time.sleep(.1)
    now, length = int(time.time() * 1000), int(interval) * 60000
    path.write_text(json.dumps([bars[t] for t in sorted(bars) if t + length <= now and t >= DATA_START]))


def load(symbol):
    b4 = json.loads((cache / f'{symbol}-240.json').read_text())
    b1 = json.loads((cache / f'{symbol}-60.json').read_text())
    return b4, b1


def trades_for(symbol, b4, b1, cfg):
    highs, lows, closes = [b[2] for b in b4], [b[3] for b in b4], [b[4] for b in b4]
    st, e200, a = trend.supertrend(highs, lows, closes), trend.ema(closes, 200), trend.atr(highs, lows, closes)
    h1_index = {b[0]: k for k, b in enumerate(b1)}
    closes_at = {b[0] + H4: n for n, b in enumerate(b4)}
    out, i = [], 1
    while i < len(b4) - 1:
        if b4[i][0] < TEST_START or None in (st[i], st[i - 1], e200[i], a[i]) or st[i] == st[i - 1]:
            i += 1
            continue
        side = 1 if st[i] == 1 and closes[i] > e200[i] else -1 if st[i] == -1 and closes[i] < e200[i] else 0
        start = b4[i + 1][0]
        if not side or start not in h1_index:
            i += 1
            continue
        trade, exit_time = manage(side, b4, b1, h1_index[start], i, st, a[i], dict(cfg, _closes=closes_at))
        if trade:
            out.append(dict(trade, symbol=symbol, opened=start))
        # next entry only after this trade closed (one position per coin)
        while i < len(b4) - 1 and b4[i + 1][0] <= exit_time:
            i += 1
        i += 1
    return out


def manage(side, b4, b1, k, i, st, atr_value, cfg):
    raw = b1[k][1]
    entry = raw * (1 + side * SLIP)
    unit = cfg['stop_atr'] * atr_value
    qty = min(RISK / unit, 300 * RISK / raw)
    risk = qty * unit
    stop = raw - side * unit
    one_r = raw + side * unit
    be_level = entry * (1 + side * (2 * FEE + trend.BREAKEVEN_BUFFER))
    left, realized, fees = qty, 0., FEE * qty * entry
    half_time = None
    armed = False
    pending_stop = None
    four_h_close = cfg['_closes']
    t0 = b1[k][0]
    best = None

    def fill(price, amount):
        nonlocal left, realized, fees
        px = price * (1 - side * SLIP)
        realized += side * (px - entry) * amount
        fees += FEE * px * amount
        left -= amount

    def done(t, reason):
        pnl = realized - fees
        return dict(pnl=pnl, r=pnl / risk, reason=reason, half=half_time is not None, hold_h=(t - t0) / H1), t

    while k < len(b1):
        t, o, h, l, c = b1[k]
        if pending_stop is not None:
            stop = pending_stop if side * (pending_stop - stop) > 0 else stop
            pending_stop = None
        # flip exit: a 4h candle that closed at time t turned against the position -> exit at this open
        n = four_h_close.get(t)
        if n is not None and n > i and st[n] == -side:
            fill(o, left)
            return done(t, 'flip')
        adverse, favour = (l, h) if side == 1 else (h, l)
        if side * (adverse - stop) <= 0:
            fill(min(o, stop) if side == 1 else max(o, stop), left)
            return done(t, 'breakeven' if armed and stop == be_level else 'stop')
        if cfg['time_cut_h'] and half_time is None and t + H1 - t0 >= cfg['time_cut_h'] * H1:
            fill(c, left)
            return done(t + H1, 'time_cut')
        if (cfg['half_pct'] or cfg.get('half_r')) and half_time is None:
            level = raw * (1 + side * cfg['half_pct'] / 100) if cfg['half_pct'] else raw + side * cfg['half_r'] * unit
            if side * (favour - level) >= 0:
                fill(max(o, level) if side == 1 else min(o, level), left / 2)
                half_time = t
                if cfg['be_on_half']:
                    pending_stop = be_level
        if cfg['rest_min'] is not None and half_time is not None and t + H1 > half_time + cfg['rest_min'] * 60000:
            # live: close the rest at the first price where it is net positive after all fees
            entry_fee_share = FEE * entry * left
            target = (entry + side * (entry_fee_share + trend.BREAKEVEN_BUFFER * entry * left) / left) / (1 - side * FEE)
            target /= (1 - side * SLIP)  # bar price whose filled price clears the fees
            if side * (favour - target) >= 0:
                fill(max(o, target) if side == 1 else min(o, target), left)
                return done(t, 'rest_profit')
        if cfg['be_1r'] and not armed and side * (favour - one_r) >= 0:
            armed = True
            pending_stop = be_level
        best = favour if best is None or side * (favour - best) > 0 else best
        if cfg.get('trail_atr') and armed:
            level = best - side * cfg['trail_atr'] * atr_value
            target = level if pending_stop is None or side * (level - pending_stop) > 0 else pending_stop
            pending_stop = target
        k += 1
    return None, b1[-1][0]


def run(cfg):
    trades = []
    for s in trend.SYMBOLS:
        try:
            b4, b1 = load(s)
        except FileNotFoundError:
            continue
        if cfg.get('donchian'):
            trades += donchian_for(s, b4, b1, cfg)
            continue
        if len(b4) < 300:
            continue
        trades += trades_for(s, b4, b1, cfg)
    return trades


def stats(tr):
    if not tr:
        return dict(n=0)
    wins = [t['r'] for t in tr if t['r'] > 0]
    losses = [t['r'] for t in tr if t['r'] <= 0]
    eq = peak = dd = 0.
    for t in sorted(tr, key=lambda t: t['opened']):
        eq += t['r']; peak = max(peak, eq); dd = max(dd, peak - eq)
    return dict(n=len(tr), win=round(100 * len(wins) / len(tr)), avg_win=round(sum(wins) / max(1, len(wins)), 2),
                avg_loss=round(sum(losses) / max(1, len(losses)), 2), exp_r=round(sum(t['r'] for t in tr) / len(tr), 3),
                total_r=round(sum(t['r'] for t in tr), 1), max_dd_r=round(dd, 1),
                full_stops=sum(1 for t in tr if t['r'] <= -.9))


def with_slots(trades, slots=4):
    """Live keeps at most `slots` trend positions per exchange; larger market cap first."""
    order = {s: i for i, s in enumerate(trend.SYMBOLS)}
    kept, open_until = [], []
    for t in sorted(trades, key=lambda t: (t['opened'], order[t['symbol']])):
        open_until = [u for u in open_until if u > t['opened']]
        if len(open_until) < slots:
            kept.append(t)
            open_until.append(t['opened'] + t['hold_h'] * H1)
    return kept


def by_year(tr):
    out = {}
    for t in tr:
        y = datetime.fromtimestamp(t['opened'] / 1000, timezone.utc).strftime('%Y')
        out[y] = round(out.get(y, 0) + t['r'], 1)
    return out


def donchian_for(symbol, b4, b1, cfg):
    """4h Donchian 55/20 breakout with the EMA200 side (live: app/bot/donchian.py); exits as cfg."""
    highs, lows, closes = [b[2] for b in b4], [b[3] for b in b4], [b[4] for b in b4]
    e200, a = trend.ema(closes, 200), trend.atr(highs, lows, closes)
    n = len(b4)
    entry, exits = [0] * n, [0] * n  # exits[i] == -side: the 20-bar channel broke against that side
    for i in range(55, n):
        hi55, lo55 = max(highs[i - 55:i]), min(lows[i - 55:i])
        hi20, lo20 = max(highs[i - 20:i]), min(lows[i - 20:i])
        if e200[i] is not None:
            entry[i] = 1 if closes[i] > hi55 and closes[i] > e200[i] else -1 if closes[i] < lo55 and closes[i] < e200[i] else 0
        exits[i] = -1 if closes[i] < lo20 else 1 if closes[i] > hi20 else 0
    h1_index = {b[0]: k for k, b in enumerate(b1)}
    closes_at = {b[0] + H4: k for k, b in enumerate(b4)}
    out, i = [], 55
    while i < n - 1:
        side, start = entry[i], b4[i + 1][0]
        if b4[i][0] < TEST_START or not side or a[i] is None or start not in h1_index:
            i += 1
            continue
        trade, exit_time = manage(side, b4, b1, h1_index[start], i, exits, a[i], dict(cfg, _closes=closes_at))
        if trade:
            out.append(dict(trade, symbol=symbol, opened=start))
        while i < n - 1 and b4[i + 1][0] <= exit_time:
            i += 1
        i += 1
    return out


VARIANTS = {
    'A half +1%, rest after 60 min, breakeven at 1R (Demo until 2026-11-30)': dict(half_pct=1, rest_min=60, be_1r=True),
    'B stop + trend flip only': dict(),
    'C breakeven at 1R + trend flip (Demo from 2026-11-30)': dict(be_1r=True),
    'F as A, stop 1.5 ATR': dict(stop_atr=1.5, half_pct=1, rest_min=60, be_1r=True),
    'G as A, stop 1 ATR': dict(stop_atr=1.0, half_pct=1, rest_min=60, be_1r=True),
    'I half +2%, breakeven on half, rest to flip': dict(half_pct=2, be_on_half=True, be_1r=True),
    'J as A, close if no +1% within 12 h': dict(half_pct=1, rest_min=60, be_1r=True, time_cut_h=12),
    'L half at 1R, breakeven on half, rest to flip': dict(half_r=1, be_on_half=True, be_1r=True),
    'M as C + trail 3 ATR after 1R': dict(be_1r=True, trail_atr=3),
    'N as C + trail 2 ATR after 1R': dict(be_1r=True, trail_atr=2),
    'Q half +3%, breakeven on half, rest to flip': dict(half_pct=3, be_on_half=True, be_1r=True),
}
BASE = dict(stop_atr=2.0, half_pct=0, rest_min=None, be_1r=False, be_on_half=False, time_cut_h=0)


def main():
    global cache
    if len(sys.argv) > 1:
        cache = Path(sys.argv[1])
    cache.mkdir(parents=True, exist_ok=True)
    for symbol in trend.SYMBOLS:
        for interval in ('240', '60'):
            download(symbol, interval)
    results = {}
    for name, overrides in VARIANTS.items():
        trades = with_slots(run(dict(BASE, **overrides)))
        last = [t for t in trades if t['opened'] >= SPLIT]
        results[name] = dict(all=stats(trades), last_12_months=stats(last), years=by_year(trades))
        a = results[name]['all']
        print(f"{name:72} n={a['n']:4} win={a['win']:3}% avg_win={a['avg_win']:5} avg_loss={a['avg_loss']:5} "
              f"total_r={a['total_r']:6} max_dd_r={a['max_dd_r']:5} years={results[name]['years']}", flush=True)
    # Follow-up: what replaces the main strategy (rule C exits, 4 slots each unless stated).
    rule_c = dict(BASE, be_1r=True)
    trend_trades, breakout = run(rule_c), run(dict(rule_c, donchian=True))
    portfolios = {'Trend 4h, 4 slots': with_slots(trend_trades, 4),
                  'Trend 4h, 8 slots': with_slots(trend_trades, 8),
                  'Donchian 4h 55/20, 4 slots': with_slots(breakout, 4),
                  'Trend 4h 4 slots + Donchian 4h 4 slots': with_slots(trend_trades, 4) + with_slots(breakout, 4)}
    for name, trades in portfolios.items():
        results[name] = dict(all=stats(trades), last_12_months=stats([t for t in trades if t['opened'] >= SPLIT]),
                             years=by_year(trades))
        a = results[name]['all']
        print(f"{name:72} n={a['n']:4} win={a['win']:3}% total_r={a['total_r']:6} max_dd_r={a['max_dd_r']:5} "
              f"years={results[name]['years']}", flush=True)
    Path('../reports/trend-exit-research.json').write_text(json.dumps(dict(
        generated=datetime.now(timezone.utc).isoformat(timespec='seconds'), test_start='2024-06-01',
        fee=FEE, slippage=SLIP, symbols=list(trend.SYMBOLS), results=results), indent=1))


if __name__ == '__main__':
    main()
