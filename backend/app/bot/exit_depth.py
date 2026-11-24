"""Pre-entry BingX Demo decision using executable exit-side liquidity."""
from math import isfinite

from app.exchanges.bybit import floor_to_step


MIN_TRAIL_REWARD_RISK = .03


def estimate(levels, qty, sign, mark, entry, trigger, fee, policy):
    remaining = qty
    cost = 0.
    previous = None
    for level in levels:
        price, size = map(float, level[:2])
        if not (isfinite(price) and isfinite(size) and price > 0 and size > 0):
            raise ValueError("invalid level")
        if previous is not None and sign * (price - previous) >= 0:
            raise ValueError("unordered book")
        previous = price
        take = min(remaining, size)
        cost += take * price
        remaining -= take
        if remaining <= qty * 1e-12:
            break
    else:
        return dict(qty=qty, reason="insufficient_depth", visible_qty=qty - remaining)

    vwap = cost / qty
    # Project the observed mark-to-VWAP shortfall onto the first trailing trigger.
    concession = max(0., sign * (mark - vwap) / mark)
    slippage = max(trigger * concession, entry * policy["execution_percent"] / 100)
    projected_exit = trigger - sign * slippage
    fees = qty * fee * (entry + projected_exit)
    net = qty * (sign * (projected_exit - entry) - entry * policy["buffer_percent"] / 100) - fees
    return dict(qty=qty, exit_vwap=vwap, concession_bps=concession * 10000,
                projected_exit=projected_exit, estimated_fees=fees, projected_net=net,
                reason="positive_net" if net > 0 else "nonpositive_net")


def decision(side, entry, qty, fee, rules, policy, paper, quote, depth, *, enforce=False):
    record = dict(version=1, action="unknown", full_qty=qty)
    if enforce:
        record.update(version=2, enforced=True, min_reward_risk=MIN_TRAIL_REWARD_RISK)
        if not isfinite(paper["planned_loss"]) or paper["planned_loss"] <= 0:
            return {**record, "reason": "invalid_planned_loss"}
    if not paper["trail_enabled"]:
        return {**record, "action": "skip", "reason": "trail_disabled"}
    if not depth or not quote:
        return {**record, "reason": "missing_book"}
    stamp = quote["exchange_ms"]
    if not -3000 <= paper["decision_ms"] - stamp <= 5000:
        return {**record, "reason": "stale_book"}
    sign = 1 if side == "Buy" else -1
    book_side = "bids" if sign == 1 else "asks"
    mid = (quote["bid"] + quote["ask"]) / 2
    record.update(book_side=book_side, midpoint=mid, exchange_ms=stamp)
    mark = depth.get("mark")
    if not mark or abs(mark["observed_ms"] - stamp) > 3000:
        return {**record, "reason": "missing_contemporaneous_mark"}
    record.update(mark=mark["price"], mark_observed_ms=mark["observed_ms"])
    try:
        levels = depth[book_side]
        if not levels or float(levels[0][0]) != quote["bid" if sign == 1 else "ask"]:
            raise ValueError("mismatched top")
        for label, size in (("full", qty), ("half", floor_to_step(qty / 2, rules["qty_step"]))):
            if size <= 0 or size < rules["min_qty"] or size * entry < rules["min_notional"]:
                record[label] = dict(qty=size, reason="below_minimum")
            else:
                record[label] = estimate(levels, size, sign, mark["price"], entry, paper["first_trigger"], fee, policy)
    except (KeyError, TypeError, ValueError, IndexError, OverflowError):
        return {**record, "reason": "invalid_book"}
    if enforce:
        for label in ("full", "half"):
            estimate_result = record[label]
            planned_loss = paper["planned_loss"] * estimate_result["qty"] / qty
            estimate_result.update(planned_loss=planned_loss, required_net=planned_loss * MIN_TRAIL_REWARD_RISK)
            if (estimate_result["reason"] == "positive_net"
                    and estimate_result["projected_net"] < estimate_result["required_net"]):
                estimate_result["reason"] = "insufficient_reward_for_risk"
    for label, action in (("full", "keep"), ("half", "reduce")):
        if record[label]["reason"] == "positive_net":
            return {**record, "action": action, "paper_qty": record[label]["qty"]}
    return {**record, "action": "skip", "paper_qty": 0}
