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


VERSIONS = ('risk_reward_v1', 'risk_reward_v2')


def policy_snapshot(atr, stop, execution_percent, buffer_percent, version='risk_reward_v1',
                    reward_risk=1.0, trail_atr=.5, trail_risk=.35, tp_trail_steps=3, tp_step_risk=.5):
    """Exit rules saved with each trade, so later config changes never move them.

    v1: TP at 1.5R net, trailing starts at +1R.
    v2: TP closer (reward_risk, default 1R net) and trailing starts as soon as
        unrealised profit covers both taker fees plus the execution buffer;
        the first trailing stop then sits at that fee break-even price.
        Once trailing is live and the trade is net positive, the fixed TP moves
        out by tp_step_risk R each time price comes within one step of it, at
        most tp_trail_steps times; after that the TP stays fixed.
    """
    if version == 'risk_reward_v2':
        return dict(version=version, atr=atr, initial_stop=stop,
                    reward_risk=reward_risk, activation_risk=0., trail_atr=trail_atr,
                    trail_risk=trail_risk, tp_trail_steps=tp_trail_steps,
                    tp_step_risk=tp_step_risk, execution_percent=execution_percent,
                    buffer_percent=buffer_percent)
    return dict(version='risk_reward_v1', atr=atr, initial_stop=stop,
                reward_risk=1.5, activation_risk=1., trail_atr=.75,
                execution_percent=execution_percent, buffer_percent=buffer_percent)


def volatility_floor_percent(entry, atr, configured_floor):
    """Demo floor follows 1.5 ATR within 0.9% and the existing floor."""
    if not all(isfinite(value) and value > 0 for value in (entry, atr)):
        raise ValueError("Invalid volatility inputs")
    return min(configured_floor, max(.9, 150 * atr / entry))


def structural_stop(side, entry, atr, anchor, tick, min_percent=.4, atr_multiple=1.):
    if anchor is None or not all(isfinite(x) and x > 0 for x in (entry, atr, anchor, tick)):
        raise ValueError('Missing or invalid structural stop')
    distance = max(atr*atr_multiple, entry*min_percent/100,
                   entry-anchor if side == 'Buy' else anchor-entry)
    stop = away_from(entry, entry-distance if side == 'Buy' else entry+distance, tick)
    if stop <= 0:
        raise ValueError('Structural stop is not positive')
    return stop


def plan(side, entry, fee, tick, policy, steps=0):
    """Exit prices; steps > 0 moves the fixed TP out by that many tp_step_risk R."""
    if side not in ('Buy', 'Sell') or policy.get('version') not in VERSIONS:
        raise ValueError('Invalid exit policy')
    stop = policy['initial_stop']
    if (side == 'Buy' and stop >= entry) or (side == 'Sell' and stop <= entry):
        raise ValueError('Fill crossed the original stop')
    risk = stop_loss_cost(entry, stop, fee, policy['execution_percent'])
    buffer = policy['execution_percent'] + policy['buffer_percent']
    def net_price(amount):
        return net_profit_price(side, entry, fee, amount/entry*100, buffer)
    reward = policy['reward_risk'] + steps*policy.get('tp_step_risk', 0)
    target = away_from(entry, net_price(reward*risk), tick)
    distance = max(tick, round_to_step(max(entry*.0005,
                    min(policy['atr']*policy['trail_atr'], policy.get('trail_risk', .5)*risk)), tick))
    if 'trail_gap_cap_percent' in policy:
        gap_cap = max(tick, round_to_step(entry * policy['trail_gap_cap_percent'] / 100, tick))
        distance = min(distance, gap_cap)
    lock_price = net_price(entry * policy.get('trail_lock_percent', 0) / 100)
    sign = 1 if side == 'Buy' else -1
    activation = sign*max(sign*net_price(policy['activation_risk']*risk),
                          sign*lock_price+distance)
    activation = away_from(entry, activation, tick)
    if target <= 0 or activation <= 0:
        raise ValueError('Target or activation is not positive')
    return dict(target=target, stop=stop, unit_risk=risk, distance=distance,
                activation=activation, break_even=away_from(entry, net_price(0), tick),
                trail_enabled=sign*(target-activation)>0)


def first_trailing_exit(side, entry, qty, fee, policy, plan):
    """Estimate the first retracement exit using the entry plan's cost assumptions."""
    sign = 1 if side == "Buy" else -1
    trigger = plan["activation"] - sign * plan["distance"]
    gross = qty * sign * (trigger - entry)
    fees = qty * fee * (entry + trigger)
    slippage = qty * entry * policy["execution_percent"] / 100
    buffer = qty * entry * policy["buffer_percent"] / 100
    return dict(first_trigger=trigger, gross_at_trigger=gross, estimated_fees=fees,
                estimated_slippage=slippage, cost_buffer=buffer,
                planned_lock=gross - fees - slippage - buffer)


def has_target_room(side, target, limit):
    return limit is not None and isfinite(limit) and (
        target <= limit if side == 'Buy' else target >= limit)

def fit_spot_reward(side, entry, fee, tick, policy, limit):
    """Pick the largest initial Demo reward tier that fits the spot quote.

    The existing entry gate rejects the signal if even the smallest tier fails.
    Keep the selected policy with the trade so fill reconciliation uses it too.
    """
    for reward in sorted({policy['reward_risk'], 0.9, 0.8}, reverse=True):
        if reward > policy['reward_risk']:
            continue
        candidate = {**policy, 'reward_risk': reward}
        target = plan(side, entry, fee, tick, candidate)['target']
        if has_target_room(side, target, limit):
            return candidate
    return candidate
