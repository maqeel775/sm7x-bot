"""Work out why a position closed when the exchange does not say.

Bybit's closed-PnL record names the reason. BingX and WEEX only return fills, so
the reason is inferred from where the position closed relative to its targets.
Market orders on demo venues can slip past the trigger, so a close at or beyond
the stop counts as the stop, and at or beyond the target counts as the target.
"""
from sqlalchemy import select

from app.bot import trend
from app.models import BotTrade

UNKNOWN = ("closed_on_bybit", "closed_on_exchange")


def fallback(trade) -> str:
    return "closed_on_bybit" if getattr(trade, "exchange_name", None) in (None, "Bybit") else "closed_on_exchange"


def infer(trade) -> str:
    unknown = fallback(trade)
    exit_price, entry = trade.exit_price, trade.entry_price
    if exit_price is None or entry is None or trade.stop_loss is None or trade.take_profit is None:
        return unknown
    signal = trade.signal or {}
    direction = 1 if trade.side == "Buy" else -1
    if signal.get("strategy") in trend.FOUR_HOUR_STRATEGIES:
        # No take profit: only the exchange stop closes it without the worker.
        tolerance = abs(entry - trade.stop_loss) * 0.25
        return "stop_loss" if direction * (exit_price - trade.stop_loss) <= tolerance else unknown
    tolerance = abs(trade.take_profit - entry) * 0.25
    if not signal.get("floating_tp") and direction * (exit_price - trade.take_profit) >= -tolerance:
        return "take_profit"
    if direction * (exit_price - trade.stop_loss) <= tolerance:
        return "stop_loss"
    low, high = sorted((trade.stop_loss, trade.take_profit))
    if signal.get("trailing") and (low < exit_price < high or
            (signal.get("floating_tp") and direction * (exit_price - trade.take_profit) >= 0)):
        return "trailing_stop"
    return unknown


def relabel_unknown_closes(session) -> int:
    """Give closed trades still labelled 'closed on exchange' their inferred reason."""
    changed = 0
    trades = session.scalars(select(BotTrade).where(
        BotTrade.status == "closed", BotTrade.exit_reason == "closed_on_exchange",
        BotTrade.exit_price.is_not(None)))
    for trade in trades:
        reason = infer(trade)
        if reason != trade.exit_reason:
            trade.exit_reason = reason
            changed += 1
    return changed
