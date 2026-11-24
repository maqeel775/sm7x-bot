"""Top-30 Supertrend + EMA200 sized exactly like the live Demo bot. Research only.

Bot rule (deploy/compose.yml demo env, engine.open_one):
- margin per position <= 5% of equity (and <= available margin),
- leverage = min(15, the pair's maximum leverage),
- notional <= margin / (1/leverage + fee),
- 'risk' sizing also caps quantity so the stop loss costs <= 0.25% of equity, where the
  per-unit stop cost is |entry-stop| + fee*(entry+stop) + 0.15% of entry (strategy.stop_loss_cost).
- 'margin' sizing uses the full 5% x leverage with no risk cap (BOT_SIZING_MODE=equity_margin).

Per-symbol trades come from major_trend_research.simulate. Their P&L (fees, slippage, funding)
scales linearly with quantity, so each trade is rescaled to the notional the bot would have
used given realized equity at entry. Unrealized P&L is ignored when sizing (approximation).

Run from backend: .venv/bin/python -m app.bot.major_trend_bot_sizing_research [cache_dir]
"""
import json
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

from app.bot import major_trend_research as base
from app.bot.major_trend_top30_research import TOP30

START_EQUITY = 10_000.
MARGIN_PERCENT = 5.
RISK_PERCENT = .25
RISK_SLIPPAGE_PERCENT = .15
LEVERAGE = 15
# Bybit linear maxLeverage, 25 Nov 2026.
MAX_LEVERAGE = {s: 75 for s in TOP30} | {
    'BTCUSDT': 150, 'ETHUSDT': 150, 'XRPUSDT': 100, 'SOLUSDT': 100, 'CCUSDT': 25,
    'GRAMUSDT': 50, 'SHIB1000USDT': 50, 'MUSDT': 20}
HOLDOUT_START = base.DEV_END


def year(ms):
    return datetime.fromtimestamp(ms / 1000, timezone.utc).year


def portfolio(trades, cap, sizing, start_ms):
    rank = {s: i for i, s in enumerate(TOP30)}
    pending = []  # open positions: (closed_ms, pnl, margin)
    realized, peak, max_dd_pct = START_EQUITY, START_EQUITY, 0.
    taken = []
    year_start = {}
    curve = []

    def settle(until):
        nonlocal realized, peak, max_dd_pct, pending
        done = sorted([p for p in pending if p[0] <= until])
        pending = [p for p in pending if p[0] > until]
        for closed, pnl, _ in done:
            year_start.setdefault(year(closed), realized)
            realized += pnl
            peak = max(peak, realized)
            max_dd_pct = max(max_dd_pct, 100 * (peak - realized) / peak)
            curve.append((closed, realized))

    for t in sorted((t for t in trades if t['opened'] >= start_ms),
                    key=lambda t: (t['opened'], rank[t['symbol']])):
        settle(t['opened'])
        if realized <= 0:
            break
        if cap is not None and len(pending) >= cap:
            continue
        leverage = min(LEVERAGE, MAX_LEVERAGE[t['symbol']])
        available = realized - sum(p[2] for p in pending)
        margin = min(realized * MARGIN_PERCENT / 100, available)
        if margin <= 0:
            continue
        notional = margin / (1 / leverage + base.FEE)
        risk_frac = t['stop_pct'] + base.FEE * (2 - t['stop_pct']) + RISK_SLIPPAGE_PERCENT / 100
        if sizing == 'risk':
            notional = min(notional, realized * RISK_PERCENT / 100 / risk_frac)
        scale = notional / t['notional']
        pnl = t['pnl'] * scale
        pending.append((t['closed'], pnl, notional / leverage))
        year_start.setdefault(year(t['opened']), realized)
        taken.append(dict(t, pnl_usdt=pnl, pct_of_equity=100 * pnl / realized,
                          planned_risk_pct=100 * notional * risk_frac / realized,
                          notional_pct=100 * notional / realized, leverage=leverage))
    settle(float('inf'))
    years = {}
    ys = sorted(year_start)
    for i, y in enumerate(ys):
        end = year_start[ys[i + 1]] if i + 1 < len(ys) else realized
        years[y] = round(100 * (end / year_start[y] - 1), 1)
    wins = [t for t in taken if t['pnl_usdt'] > 0]
    losses = [t for t in taken if t['pnl_usdt'] <= 0]
    span_years = (max(t['closed'] for t in taken) - start_ms) / (365.25 * 86400000)
    avg = lambda rows, key: round(sum(r[key] for r in rows) / len(rows), 2) if rows else 0.
    return dict(trades=len(taken), win_rate=round(100 * len(wins) / len(taken), 1),
                final_equity=round(realized, 0), total_return_pct=round(100 * (realized / START_EQUITY - 1), 1),
                cagr_pct=round(100 * ((realized / START_EQUITY) ** (1 / span_years) - 1), 1) if realized > 0 else -100.,
                max_drawdown_pct=round(max_dd_pct, 1), years_pct=years,
                avg_win_pct=avg(wins, 'pct_of_equity'), avg_loss_pct=avg(losses, 'pct_of_equity'),
                worst_trade_pct=round(min(t['pct_of_equity'] for t in taken), 2),
                best_trade_pct=round(max(t['pct_of_equity'] for t in taken), 2),
                avg_planned_risk_pct=avg(taken, 'planned_risk_pct'),
                avg_notional_pct=avg(taken, 'notional_pct'))


def main():
    cache = Path(sys.argv[1] if len(sys.argv) > 1 else '/tmp/sm7x-major-research')
    data = {s: base.load(s, cache) for s in TOP30}
    results = {}
    for mode in ('breakeven_1r', 'base'):
        for slip in (.0002, .0005):
            trades = [dict(t, symbol=s) for s in TOP30
                      for t in base.simulate('supertrend', data[s], slip, False, mode)]
            for sizing in ('risk', 'margin'):
                for cap in (4, 10):
                    for period, start in (('2021_on', base.REPORT_START), ('holdout_2025_on', HOLDOUT_START)):
                        label = f'{mode}/{sizing}/cap{cap}/{period}@{slip}'
                        results[label] = portfolio(trades, cap, sizing, start)
    out = dict(start_equity=START_EQUITY, margin_percent=MARGIN_PERCENT, risk_percent=RISK_PERCENT,
               leverage=LEVERAGE, symbols=TOP30, results=results)
    Path('../reports/major-trend-bot-sizing-research.json').write_text(json.dumps(out, indent=1))
    print(f'{len(results)} configurations written to reports/major-trend-bot-sizing-research.json')


if __name__ == '__main__':
    main()
