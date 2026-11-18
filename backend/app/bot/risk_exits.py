"""Versioned, fee-aware testnet exit plan shared by execution and research."""
from dataclasses import replace
from math import isfinite

from app.bot.strategy import net_profit_price, stop_loss_cost
from app.exchanges.bybit import away_from, round_to_step


def with_structure(signal, candles, hourly):
    if signal is None or len(candles) < 5 or len(hourly) < 20:
        return signal
    if signal.side == 'Buy':
        stop = min(c.low for c in candles[-5:]) - .1*signal.atr
        limit = max(c.high for c in hourly[-20:])
    else:
        stop = max(c.high for c in candles[-5:]) + .1*signal.atr
        limit = min(c.low for c in hourly[-20:])
    return replace(signal, structure_stop=stop, target_limit=limit)


def policy_snapshot(atr, stop, execution_percent, buffer_percent):
    return dict(version='risk_reward_v1', atr=atr, initial_stop=stop,
                reward_risk=1.5, activation_risk=1., trail_atr=.75,
                execution_percent=execution_percent, buffer_percent=buffer_percent)


def structural_stop(side, entry, atr, anchor, tick, min_percent=.4, atr_multiple=1.):
    if anchor is None or not all(isfinite(x) and x > 0 for x in (entry, atr, anchor, tick)):
        raise ValueError('Missing or invalid structural stop')
    distance = max(atr*atr_multiple, entry*min_percent/100,
                   entry-anchor if side == 'Buy' else anchor-entry)
    stop = away_from(entry, entry-distance if side == 'Buy' else entry+distance, tick)
    if stop <= 0:
        raise ValueError('Structural stop is not positive')
    return stop


def plan(side, entry, fee, tick, policy):
    if side not in ('Buy', 'Sell') or policy.get('version') != 'risk_reward_v1':
        raise ValueError('Invalid exit policy')
    stop = policy['initial_stop']
    if (side == 'Buy' and stop >= entry) or (side == 'Sell' and stop <= entry):
        raise ValueError('Fill crossed the original stop')
    risk = stop_loss_cost(entry, stop, fee, policy['execution_percent'])
    buffer = policy['execution_percent'] + policy['buffer_percent']
    def net_price(amount):
        return net_profit_price(side, entry, fee, amount/entry*100, buffer)
    target = away_from(entry, net_price(policy['reward_risk']*risk), tick)
    distance = max(tick, round_to_step(max(entry*.0005,
                    min(policy['atr']*policy['trail_atr'], .5*risk)), tick))
    sign = 1 if side == 'Buy' else -1
    activation = sign*max(sign*net_price(policy['activation_risk']*risk),
                          sign*net_price(0)+distance)
    activation = away_from(entry, activation, tick)
    if target <= 0 or activation <= 0:
        raise ValueError('Target or activation is not positive')
    return dict(target=target, stop=stop, unit_risk=risk, distance=distance,
                activation=activation, trail_enabled=sign*(target-activation)>0)


def has_target_room(side, target, limit):
    return limit is not None and isfinite(limit) and (
        target <= limit if side == 'Buy' else target >= limit)
