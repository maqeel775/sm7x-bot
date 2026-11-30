"""Research (2026-11-30): ICT / Smart Money Concepts entries on 1h bars for the 30 trend coins.

Run from backend/:  .venv/bin/python -m app.bot.smc_research [cache-folder]
Uses the Bybit 1h klines that app.bot.trend_exit_research downloads (same cache folder).
Writes reports/smc-research.json.

The rules below were fixed before any result was read:
- Trend filter: a long is allowed only above the 1h EMA200 and a short only below it.
- FVG retest: a bullish fair value gap is low[i] > high[i-2]. Within the next 24 bars, a limit
  buy fills at the top of the gap (high[i-2]). The stop is low[i-2], and the target is 2R.
  Bearish trades mirror this.
- Order block retest: a bearish candle j is followed within 3 bars by a close above the prior
  20-bar high, after a move of at least 1.5 ATR from the open of j+1. Within the next 48 bars, a
  limit buy fills at high[j]. The stop is low[j] - 0.1 ATR, and the target is 2R. Mirror for shorts.
- Liquidity sweep: a bar trades below the prior 20-bar low but closes back above it. Enter long at
  the next open, with the stop at the sweep bar's low and the target at 2R. Mirror for shorts.
- Killzone variant: each idea, keeping only entries between 07:00-10:00 and 12:00-15:00 UTC
  (London and New York opens).
- Exits: the stop is checked first inside a bar (pessimistic), then the target. Any position still
  open after 24 bars is closed at that bar's close.
- Skipped trades: a stop closer than 0.3% of price.
- Slots: at most 4 open positions, one per coin; larger market cap first.
- Costs: 0.055% fee plus 0.02% slippage on each side (stress: 0.05%). Funding is ignored.
- Periods: development Jun 2024 - May 2025, holdout Jun 2025 - Nov 2026.
"""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from app.bot import trend

H1 = 3600_000
DEV_START = 1717200000000      # 2024-06-01
HOLD_START = 1748736000000     # 2025-06-01
FEE = .00055
MAKER = .0002
cache = Path('/tmp/sm7x-trend-exit-research')


def bars(symbol):
    return json.loads((cache / f'{symbol}-60.json').read_text())


def setups(b):
    """Pending entries per idea: (created_bar, expires_bar, side, kind, entry or None, stop)."""
    highs, lows, opens, closes = [x[2] for x in b], [x[3] for x in b], [x[1] for x in b], [x[4] for x in b]
    e200 = trend.ema(closes, 200)
    a = trend.atr(highs, lows, closes)
    out = {'fvg': [], 'order_block': [], 'sweep': []}
    for i in range(201, len(b) - 1):
        if e200[i] is None or a[i] is None:
            continue
        up, down = closes[i] > e200[i], closes[i] < e200[i]
        if up and lows[i] > highs[i - 2]:
            out['fvg'].append((i, i + 24, 1, 'limit', highs[i - 2], lows[i - 2]))
        if down and highs[i] < lows[i - 2]:
            out['fvg'].append((i, i + 24, -1, 'limit', lows[i - 2], highs[i - 2]))
        if i >= 23:
            for j in range(i - 3, i):
                prior_high, prior_low = max(highs[i - 23:i - 3]), min(lows[i - 23:i - 3])
                if up and closes[j] < opens[j] and closes[i] > prior_high and closes[i] - opens[j + 1] >= 1.5 * a[i]:
                    out['order_block'].append((i, i + 48, 1, 'limit', highs[j], lows[j] - .1 * a[i]))
                    break
                if down and closes[j] > opens[j] and closes[i] < prior_low and opens[j + 1] - closes[i] >= 1.5 * a[i]:
                    out['order_block'].append((i, i + 48, -1, 'limit', lows[j], highs[j] + .1 * a[i]))
                    break
        lo20, hi20 = min(lows[i - 20:i]), max(highs[i - 20:i])
        if up and lows[i] < lo20 and closes[i] > lo20:
            out['sweep'].append((i, i + 1, 1, 'market', None, lows[i]))
        if down and highs[i] > hi20 and closes[i] < hi20:
            out['sweep'].append((i, i + 1, -1, 'market', None, highs[i]))
    return out


def fill_trades(symbol, b, pending, slip, killzone, maker=False, through=0.):
    trades = []
    busy_until = -1
    for created, expires, side, kind, entry, stop in pending:
        if created <= busy_until:
            continue
        k = created + 1
        filled = None
        while k <= min(expires, len(b) - 1):
            t, o, h, l, c = b[k]
            if kind == 'market':
                filled = (k, o)
                break
            if (side == 1 and l <= entry * (1 - through)) or (side == -1 and h >= entry * (1 + through)):
                filled = (k, min(o, entry) if side == 1 else max(o, entry))
                break
            k += 1
        if not filled:
            continue
        k, price = filled
        hour = datetime.fromtimestamp(b[k][0] / 1000, timezone.utc).hour
        if killzone and not (7 <= hour < 10 or 12 <= hour < 15):
            continue
        dist = side * (price - stop)
        if dist <= 0 or dist / price < .003:
            continue
        target = price + side * 2 * dist
        exit_price, reason, last = None, None, min(k + 24, len(b) - 1)
        for m in range(k, last + 1):
            _, o, h, l, c = b[m]
            if (side == 1 and l <= stop) or (side == -1 and h >= stop):
                exit_price, reason = (min(o, stop) if side == 1 else max(o, stop)) if m > k else stop, 'stop'
                break
            # On a limit order's fill bar the bar's extreme may have come before the fill, so the
            # target counts only from the next bar (no look-ahead).
            if (kind == 'market' or m > k) and ((side == 1 and h >= target) or (side == -1 and l <= target)):
                exit_price, reason = (max(o, target) if side == 1 else min(o, target)) if m > k else target, 'target'
                break
        else:
            m, exit_price, reason = last, b[last][4], 'time'
        gross = side * (exit_price - price) / dist
        # maker: the resting limit entry pays the maker fee and no slippage; the exit stays taker
        cost = ((MAKER + FEE + slip) if maker and kind == 'limit' else (2 * FEE + 2 * slip)) * price / dist
        trades.append(dict(symbol=symbol, side=side, opened=b[k][0], closed=b[m][0] + H1, r=gross - cost,
                           gross_r=gross, reason=reason))
        busy_until = m
    return trades


def with_slots(trades, slots=4):
    order = {s: i for i, s in enumerate(trend.SYMBOLS)}
    kept, open_until = [], []
    for t in sorted(trades, key=lambda t: (t['opened'], order[t['symbol']])):
        open_until = [u for u in open_until if u > t['opened']]
        if len(open_until) < slots:
            kept.append(t)
            open_until.append(t['closed'])
    return kept


def stats(tr):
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
    return dict(n=len(tr), win=round(100 * len(wins) / len(tr), 1),
                avg_win=round(sum(wins) / max(1, len(wins)), 2), avg_loss=round(sum(losses) / max(1, len(losses)), 2),
                per_trade=round(sum(t['r'] for t in tr) / len(tr), 3), total=round(sum(t['r'] for t in tr), 1),
                before_costs=round(sum(t['gross_r'] for t in tr) / len(tr), 3), max_dd=round(dd, 1),
                positive_months=f"{sum(v > 0 for v in months.values())}/{len(months)}")


def main():
    global cache
    if len(sys.argv) > 1:
        cache = Path(sys.argv[1])
    data = {s: bars(s) for s in trend.SYMBOLS if (cache / f'{s}-60.json').exists()}
    found = {s: setups(b) for s, b in data.items()}
    results = {}
    for idea in ('fvg', 'order_block', 'sweep'):
        for killzone in (False, True):
            for slip in (.0002, .0005):
                trades = []
                for s, b in data.items():
                    trades += fill_trades(s, b, found[s][idea], slip, killzone)
                trades = with_slots([t for t in trades if t['opened'] >= DEV_START])
                dev = [t for t in trades if t['opened'] < HOLD_START]
                hold = [t for t in trades if t['opened'] >= HOLD_START]
                name = f"{idea}{' + killzone' if killzone else ''} @ {slip * 100:.2f}% slippage"
                results[name] = dict(dev=stats(dev), holdout=stats(hold))
                d, h = results[name]['dev'], results[name]['holdout']
                print(f"{name:40} dev n={d['n']:5} win={d.get('win')}% per={d.get('per_trade')} total={d.get('total')} | "
                      f"holdout n={h['n']:5} win={h.get('win')}% avgW={h.get('avg_win')} avgL={h.get('avg_loss')} "
                      f"per={h.get('per_trade')} total={h.get('total')} pre-cost={h.get('before_costs')} "
                      f"dd={h.get('max_dd')} months+={h.get('positive_months')}", flush=True)
    # Sensitivity for the one idea with a pre-cost edge (added after the runs above were read):
    # a resting limit entry pays the maker fee, and fills only when price trades 0.05% through it.
    for slip in (.0002, .0005):
        trades = []
        for s, b in data.items():
            trades += fill_trades(s, b, found[s]['fvg'], slip, False, maker=True, through=.0005)
        trades = with_slots([t for t in trades if t['opened'] >= DEV_START])
        dev = [t for t in trades if t['opened'] < HOLD_START]
        hold = [t for t in trades if t['opened'] >= HOLD_START]
        name = f"fvg maker entry, fill 0.05% through @ {slip * 100:.2f}% exit slippage"
        results[name] = dict(dev=stats(dev), holdout=stats(hold))
        d, h = results[name]['dev'], results[name]['holdout']
        print(f"{name:40} dev n={d['n']:5} win={d.get('win')}% per={d.get('per_trade')} total={d.get('total')} | "
              f"holdout n={h['n']:5} win={h.get('win')}% per={h.get('per_trade')} total={h.get('total')} "
              f"pre-cost={h.get('before_costs')} dd={h.get('max_dd')} months+={h.get('positive_months')}", flush=True)
    Path('../reports/smc-research.json').write_text(json.dumps(dict(
        generated=datetime.now(timezone.utc).isoformat(timespec='seconds'), results=results), indent=1))


if __name__ == '__main__':
    main()
