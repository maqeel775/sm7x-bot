"""Research (2026-11-30): a faster third strategy that trades 1h setups only in the 4h trend's direction.

Run from backend/:  .venv/bin/python -m app.bot.short_term_research [cache-folder]
Uses the Bybit 4h and 1h klines in the cache that app.bot.trend_exit_research fills (60 coins of
trend.SYMBOLS). Writes reports/short-term-research.json.

The rules below were fixed before any result was read:
- Regime: from the last closed 4h candle. It is long when the 4h Supertrend(10, 3) is up and the
  close is above the 4h EMA200, and short in the mirror case. There is no trade in any other regime.
- Ideas (1h bars; long rules shown, shorts mirror them):
  - ema_pullback: the bar's low touches the 1h EMA20, but the bar closes above EMA20 and above its
    open.
  - rsi_dip: the 1h RSI14 crosses back above 40 from below.
  - breakout_1h: the 1h close is above the highest high of the previous 20 bars.
- Entry: at the next 1h open.
- Exit profiles, using the 1h ATR14 at the signal bar:
  - balanced: target 1.0 ATR, stop 1.0 ATR
  - win_rate: target 0.7 ATR, stop 1.4 ATR
- Exits: the stop is checked before the target inside a bar. Any trade still open is closed after
  12 bars.
- Positions: at most 4 open at a time, one per coin. Larger market cap (earlier in the list) enters
  first.
- Costs: 0.055% fee plus 0.02% slippage on each side, with 0.05% slippage as a stress test. Funding
  is ignored.
- Periods: development Jun 2024 – May 2025, holdout Jun 2025 – Nov 2026.
"""
import json
import sys
from bisect import bisect_right
from datetime import datetime, timezone
from pathlib import Path

from app.bot import trend

H1, H4 = 3600_000, 4 * 3600_000
DEV_START = 1717200000000      # 2024-06-01
HOLD_START = 1748736000000     # 2025-06-01
FEE = .00055
PROFILES = {'balanced': (1.0, 1.0), 'win_rate': (0.7, 1.4)}  # (target ATR, stop ATR)
cache = Path('/tmp/sm7x-trend-exit-research')


def rsi(closes, period=14):
    out = [None] * len(closes)
    gains = losses = 0.
    for i in range(1, len(closes)):
        d = closes[i] - closes[i - 1]
        g, l = max(d, 0), max(-d, 0)
        if i <= period:
            gains += g; losses += l
            if i == period:
                gains /= period; losses /= period
                out[i] = 100 - 100 / (1 + gains / losses) if losses else 100
            continue
        gains = (gains * (period - 1) + g) / period
        losses = (losses * (period - 1) + l) / period
        out[i] = 100 - 100 / (1 + gains / losses) if losses else 100
    return out


def regime_series(b4):
    """(close time, regime) per 4h candle: +1 long, -1 short, 0 none."""
    highs, lows, closes = [b[2] for b in b4], [b[3] for b in b4], [b[4] for b in b4]
    st, e = trend.supertrend(highs, lows, closes), trend.ema(closes, trend.EMA_PERIOD)
    out = []
    for i, b in enumerate(b4):
        r = 0
        if st[i] is not None and e[i] is not None:
            r = 1 if st[i] == 1 and closes[i] > e[i] else -1 if st[i] == -1 and closes[i] < e[i] else 0
        out.append((b[0] + H4, r))
    return out


def signals(b1, regimes):
    """{idea: [(bar index, side)]} on closed 1h bars."""
    o, h, l, c = ([b[k] for b in b1] for k in (1, 2, 3, 4))
    e20, r14, a = trend.ema(c, 20), rsi(c), trend.atr(h, l, c)
    times = [t for t, _ in regimes]
    out = {'ema_pullback': [], 'rsi_dip': [], 'breakout_1h': []}
    for i in range(21, len(b1) - 1):
        if None in (e20[i], r14[i], r14[i - 1], a[i]):
            continue
        k = bisect_right(times, b1[i][0] + H1) - 1  # last 4h candle closed by this 1h bar's close
        side = regimes[k][1] if k >= 0 else 0
        if not side:
            continue
        if side == 1:
            if l[i] <= e20[i] < c[i] and c[i] > o[i]:
                out['ema_pullback'].append((i, 1))
            if r14[i - 1] < 40 <= r14[i]:
                out['rsi_dip'].append((i, 1))
            if c[i] > max(h[i - 20:i]):
                out['breakout_1h'].append((i, 1))
        else:
            if h[i] >= e20[i] > c[i] and c[i] < o[i]:
                out['ema_pullback'].append((i, -1))
            if r14[i - 1] > 60 >= r14[i]:
                out['rsi_dip'].append((i, -1))
            if c[i] < min(l[i - 20:i]):
                out['breakout_1h'].append((i, -1))
    return out, a


def trades_for(symbol, b1, sigs, atr, profile, slip):
    target_atr, stop_atr = PROFILES[profile]
    out, busy = [], -1
    for i, side in sigs:
        if i <= busy or i + 1 >= len(b1):
            continue
        k = i + 1
        price = b1[k][1]
        dist = stop_atr * atr[i]
        if dist / price < .002:  # costs would be most of 1R
            continue
        stop, target = price - side * dist, price + side * target_atr * atr[i]
        last = min(k + 11, len(b1) - 1)
        for m in range(k, last + 1):
            _, o, h, l, c = b1[m]
            if (side == 1 and l <= stop) or (side == -1 and h >= stop):
                exit_price, reason = (min(o, stop) if side == 1 else max(o, stop)) if m > k else stop, 'stop'
                break
            if (side == 1 and h >= target) or (side == -1 and l <= target):
                exit_price, reason = (max(o, target) if side == 1 else min(o, target)) if m > k else target, 'target'
                break
        else:
            m, exit_price, reason = last, b1[last][4], 'time'
        gross = side * (exit_price - price) / dist
        cost = (2 * FEE + 2 * slip) * price / dist
        out.append(dict(symbol=symbol, opened=b1[k][0], closed=b1[m][0] + H1, r=gross - cost, gross_r=gross, reason=reason))
        busy = m
    return out


def with_slots(trades, slots=4):
    order = {s: i for i, s in enumerate(trend.SYMBOLS)}
    kept, open_until = [], []
    for t in sorted(trades, key=lambda t: (t['opened'], order[t['symbol']])):
        open_until = [u for u in open_until if u > t['opened']]
        if len(open_until) < slots:
            kept.append(t)
            open_until.append(t['closed'])
    return kept


def stats(tr, days):
    if not tr:
        return dict(n=0)
    wins = [t['r'] for t in tr if t['r'] > 0]
    losses = [t['r'] for t in tr if t['r'] <= 0]
    eq = peak = dd = 0.
    months = {}
    for t in sorted(tr, key=lambda t: t['closed']):
        eq += t['r']; peak = max(peak, eq); dd = max(dd, peak - eq)
        m = datetime.fromtimestamp(t['opened'] / 1000, timezone.utc).strftime('%Y-%m')
        months[m] = months.get(m, 0) + t['r']
    return dict(n=len(tr), per_day=round(len(tr) / days, 1), win=round(100 * len(wins) / len(tr), 1),
                avg_win=round(sum(wins) / max(1, len(wins)), 2), avg_loss=round(sum(losses) / max(1, len(losses)), 2),
                per_trade=round(sum(t['r'] for t in tr) / len(tr), 3), total=round(sum(t['r'] for t in tr), 1),
                before_costs=round(sum(t['gross_r'] for t in tr) / len(tr), 3), max_dd=round(dd, 1),
                positive_months=f"{sum(v > 0 for v in months.values())}/{len(months)}")


def main():
    global cache
    if len(sys.argv) > 1:
        cache = Path(sys.argv[1])
    data = {}
    for s in trend.SYMBOLS:
        try:
            b4 = json.loads((cache / f'{s}-240.json').read_text())
            b1 = json.loads((cache / f'{s}-60.json').read_text())
        except FileNotFoundError:
            continue
        if len(b4) > 260:
            data[s] = (b1, *signals(b1, regime_series(b4)))
    end = max(b1[-1][0] for b1, _, _ in data.values())
    dev_days, hold_days = (HOLD_START - DEV_START) / 86400_000, (end - HOLD_START) / 86400_000
    results = {}
    print(f'{len(data)} coins')
    for idea in ('ema_pullback', 'rsi_dip', 'breakout_1h'):
        for profile in PROFILES:
            for slip in (.0002, .0005):
                trades = []
                for s, (b1, sigs, atr) in data.items():
                    trades += trades_for(s, b1, sigs[idea], atr, profile, slip)
                trades = with_slots([t for t in trades if t['opened'] >= DEV_START])
                dev = stats([t for t in trades if t['opened'] < HOLD_START], dev_days)
                hold = stats([t for t in trades if t['opened'] >= HOLD_START], hold_days)
                name = f'{idea} / {profile} @ {slip * 100:.2f}%'
                results[name] = dict(dev=dev, holdout=hold)
                print(f"{name:34} dev win={dev.get('win')}% per={dev.get('per_trade')} | holdout n={hold['n']} "
                      f"per_day={hold.get('per_day')} win={hold.get('win')}% avgW={hold.get('avg_win')} "
                      f"avgL={hold.get('avg_loss')} per={hold.get('per_trade')} pre-cost={hold.get('before_costs')} "
                      f"total={hold.get('total')} dd={hold.get('max_dd')} months+={hold.get('positive_months')}", flush=True)
    Path('../reports/short-term-research.json').write_text(json.dumps(dict(
        generated=datetime.now(timezone.utc).isoformat(timespec='seconds'), results=results), indent=1))


if __name__ == '__main__':
    main()
