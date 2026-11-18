"""UTC calendar-day reporting; rollover changes queries, never trade records."""
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import case, func, select

from app.models import BotTrade


def day_bounds(day: date | None = None, now: datetime | None = None):
    instant = now or datetime.now(timezone.utc)
    day = day or instant.astimezone(timezone.utc).date()
    start = datetime.combine(day, datetime.min.time(), timezone.utc)
    return start, start + timedelta(days=1)


def daily_stats(db, user_id, day=None):
    start, end = day_bounds(day)
    opened = db.scalar(select(func.count()).select_from(BotTrade).where(
        BotTrade.user_id == user_id, BotTrade.opened_at >= start, BotTrade.opened_at < end)) or 0
    row = db.execute(select(
        func.count(), func.count(BotTrade.pnl),
        func.coalesce(func.sum(case((BotTrade.pnl > 0, 1), else_=0)), 0),
        func.coalesce(func.sum(case((BotTrade.pnl < 0, 1), else_=0)), 0),
        func.coalesce(func.sum(case((BotTrade.pnl > 0, BotTrade.pnl), else_=0)), 0),
        func.coalesce(func.sum(case((BotTrade.pnl < 0, BotTrade.pnl), else_=0)), 0),
        func.coalesce(func.sum(BotTrade.pnl), 0),
    ).where(BotTrade.user_id == user_id, BotTrade.status == 'closed',
            BotTrade.closed_at >= start, BotTrade.closed_at < end)).one()
    closed, known, wins, losses, profit, loss, net = row
    return dict(day=start.date().isoformat(), timezone='UTC', trades=opened,
                closed=closed, wins=wins, losses=losses, pending_pnl=closed-known,
                profit=round(float(profit), 2), loss=round(float(loss), 2),
                pnl=round(float(net), 2), win_rate=round(wins/known*100, 1) if known else None,
                starts_at=start, resets_at=end)


def history_days(db, user_id, today):
    """PostgreSQL timezone conversion is explicit, independent of session timezone."""
    start, _ = day_bounds(today)
    bucket = func.date(func.timezone('UTC', BotTrade.closed_at))
    rows = db.execute(select(bucket, func.count(), func.coalesce(func.sum(BotTrade.pnl), 0))
        .where(BotTrade.user_id == user_id, BotTrade.status == 'closed', BotTrade.closed_at < start)
        .group_by(bucket).order_by(bucket.desc())).all()
    return [dict(day=str(day), closed=count, pnl=round(float(pnl), 2)) for day, count, pnl in rows]
