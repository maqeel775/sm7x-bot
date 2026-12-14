"""UTC calendar-day reporting; rollover changes queries, never trade records."""
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import case, func, select

from app.bot import trend
from app.models import BotTrade


def day_bounds(day: date | None = None, now: datetime | None = None):
    instant = now or datetime.now(timezone.utc)
    day = day or instant.astimezone(timezone.utc).date()
    start = datetime.combine(day, datetime.min.time(), timezone.utc)
    return start, start + timedelta(days=1)


def trade_scope(user_id, exchange_name):
    conditions = [BotTrade.user_id == user_id]
    if exchange_name:
        conditions.append(BotTrade.exchange_name == exchange_name)
    return conditions


def daily_stats(db, user_id, day=None, exchange_name=None):
    start, end = day_bounds(day)
    return period_stats(db, user_id, start, end, exchange_name)


def report_bounds(period, today, date_from=None, date_to=None):
    """Inclusive calendar dates; SQL upper bound is the following UTC midnight."""
    if period == 'today':
        first = last = today
    elif period == 'yesterday':
        first = last = today - timedelta(days=1)
    elif period == 'week':
        first, last = today - timedelta(days=today.weekday()), today
    elif period == 'last_week':  # the previous Monday through Sunday
        first = today - timedelta(days=today.weekday() + 7)
        last = first + timedelta(days=6)
    elif period == 'last_month':
        last = today.replace(day=1) - timedelta(days=1)
        first = last.replace(day=1)
    elif period == 'custom':
        if not date_from or not date_to:
            raise ValueError('Choose both a start and an end date.')
        first, last = date_from, date_to
    else:
        raise ValueError('Choose a valid history period.')
    if first > last:
        raise ValueError('Start date must be on or before end date.')
    if last > today:
        raise ValueError('Choose today or an earlier UTC date.')
    return day_bounds(first)[0], day_bounds(last)[1]


def period_stats(db, user_id, start, end, exchange_name=None):
    opened = db.scalar(select(func.count()).select_from(BotTrade).where(
        *trade_scope(user_id, exchange_name), BotTrade.status.in_(("open", "closing", "closed")), BotTrade.opened_at >= start, BotTrade.opened_at < end)) or 0
    row = db.execute(select(
        func.count(), func.count(BotTrade.pnl),
        func.count().filter(BotTrade.signal["settlement"]["funding_estimated"].as_boolean().is_(True)),
        func.coalesce(func.sum(case((BotTrade.pnl > 0, 1), else_=0)), 0),
        func.coalesce(func.sum(case((BotTrade.pnl < 0, 1), else_=0)), 0),
        func.coalesce(func.sum(case((BotTrade.pnl > 0, BotTrade.pnl), else_=0)), 0),
        func.coalesce(func.sum(case((BotTrade.pnl < 0, BotTrade.pnl), else_=0)), 0),
        func.coalesce(func.sum(BotTrade.pnl), 0),
    ).where(*trade_scope(user_id, exchange_name), BotTrade.status == 'closed',
            BotTrade.closed_at >= start, BotTrade.closed_at < end)).one()
    closed, known, estimated, wins, losses, profit, loss, net = row
    profit, loss, net = float(profit), float(loss), float(net)
    booked = 0.
    halves = 0
    for part, when, counted in half_parts(db, user_id, exchange_name, end):
        if start <= when < end:  # each booked half is listed as a closed row of its own
            halves += 1
            closed, known = closed + 1, known + 1
            wins, losses = wins + (part > 0), losses + (part < 0)
        # A trend half close counts on the day it was booked. The trade's final P&L covers the
        # whole position, so that half is taken back out on its closing day if booked earlier.
        if start <= when < end and not counted(start, end):
            booked += part
        elif counted(start, end) and when < start:
            part = -part
        else:
            continue
        net += part
        if part > 0:
            profit += part
        else:
            loss += part
    return dict(day=start.date().isoformat(), date_from=start.date().isoformat(),
                date_to=(end-timedelta(days=1)).date().isoformat(), timezone='UTC', trades=opened,
                closed=closed, wins=wins, losses=losses, pending_pnl=closed-known, estimated_funding_trades=estimated,
                profit=round(profit, 2), loss=round(loss, 2), booked_open=round(booked, 2), half_closes=halves,
                pnl=round(net, 2), win_rate=round(wins/known*100, 1) if known else None,
                starts_at=start, resets_at=end)


def history_days(db, user_id, today, exchange_name=None):
    """PostgreSQL timezone conversion is explicit, independent of session timezone."""
    start, _ = day_bounds(today)
    bucket = func.date(func.timezone('UTC', BotTrade.closed_at))
    rows = db.execute(select(bucket, func.count(), func.coalesce(func.sum(BotTrade.pnl), 0))
        .where(*trade_scope(user_id, exchange_name), BotTrade.status == 'closed', BotTrade.closed_at < start)
        .group_by(bucket).order_by(bucket.desc())).all()
    days = {str(day): [count, float(pnl)] for day, count, pnl in rows}
    for part, when, counted in half_parts(db, user_id, exchange_name, start):
        booked_day = when.date().isoformat()
        closed_day = counted.closed_day
        if closed_day == booked_day:
            continue
        if booked_day < today.isoformat():
            days.setdefault(booked_day, [0, 0.])[1] += part
        if closed_day and closed_day < today.isoformat():
            days.setdefault(closed_day, [0, 0.])[1] -= part
    return [dict(day=day, closed=count, pnl=round(pnl, 2)) for day, (count, pnl) in sorted(days.items(), reverse=True)]


class _Counted:
    """Whether a trade's final P&L is inside [start, end)."""
    def __init__(self, trade):
        closed = trade.closed_at
        if closed is not None and closed.tzinfo is None:
            closed = closed.replace(tzinfo=timezone.utc)
        self.closed = closed if trade.status == "closed" and trade.pnl is not None else None
        self.closed_day = self.closed.date().isoformat() if self.closed else None

    def __call__(self, start, end):
        return self.closed is not None and start <= self.closed < end


def half_parts(db, user_id, exchange_name, before):
    """(booked P&L, booking time, counted) for every trend half close booked before `before`."""
    trades = db.scalars(select(BotTrade).where(
        *trade_scope(user_id, exchange_name), BotTrade.opened_at < before,
        BotTrade.signal["strategy"].as_string().in_(trend.FOUR_HOUR_STRATEGIES))).all()
    parts = []
    for trade in trades:
        state = (trade.signal or {}).get("trend") or {}
        if state.get("half_pnl") is None or not state.get("half_booked_at"):
            continue
        when = datetime.fromisoformat(state["half_booked_at"])
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        if when < before:
            parts.append((float(state["half_pnl"]), when, _Counted(trade)))
    return parts
