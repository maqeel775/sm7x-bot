"""Subscription plans and the checks that use them.

A user subscribes before connecting an exchange. While a plan is active the bot
can be started; when it ends the worker stops the bot and closes its positions.
The 1-week plan is free for now; longer plans are listed as coming soon.
"""

from datetime import datetime, timedelta, timezone

from sqlalchemy import exists, insert, select

from app.models import ExchangeConnection, Subscription

PLANS = [
    {"id": "week", "name": "1 week", "days": 7, "price": "Free", "available": True},
    {"id": "two_weeks", "name": "2 weeks", "days": 14, "price": None, "available": False},
    {"id": "month", "name": "1 month", "days": 30, "price": None, "available": False},
]
PLANS_BY_ID = {plan["id"]: plan for plan in PLANS}

NO_PLAN = "Choose a plan on the Exchanges page before connecting an exchange."
PLAN_ENDED = "Your plan has ended. Choose a plan on the Exchanges page to start the bot again."


def plan_end(start: datetime, days: int) -> datetime:
    """Plans end exactly at 00:00 UTC, when the UTC date changes.

    The end is the first 00:00 UTC at or after start + days, so a plan always
    lasts at least its full length: a 1-week plan bought on 24 Nov at 16:57 UTC
    ends on 2 Dec at 00:00 UTC.
    """
    end = aware(start).astimezone(timezone.utc) + timedelta(days=days)
    midnight = end.replace(hour=0, minute=0, second=0, microsecond=0)
    return midnight if midnight == end else midnight + timedelta(days=1)


def plan_list(now: datetime | None = None) -> list[dict]:
    """The plans, each with the exact end it would have if bought now."""
    now = now or datetime.now(timezone.utc)
    return [{**plan, "ends_at": plan_end(now, plan["days"])} for plan in PLANS]


def aware(moment: datetime) -> datetime:
    """Treat stored times without a zone as UTC."""
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def is_active(subscription: Subscription | None, now: datetime | None = None) -> bool:
    now = now or datetime.now(timezone.utc)
    return subscription is not None and aware(subscription.expires_at) > now


def current(db, user_id: int) -> Subscription | None:
    return db.scalar(select(Subscription).where(Subscription.user_id == user_id))


def active(db, user_id: int, now: datetime | None = None) -> Subscription | None:
    subscription = current(db, user_id)
    return subscription if is_active(subscription, now) else None


def describe(subscription: Subscription | None, now: datetime | None = None) -> dict | None:
    if subscription is None:
        return None
    plan = PLANS_BY_ID.get(subscription.plan, {"name": subscription.plan})
    return {
        "plan": subscription.plan,
        "name": plan["name"],
        "started_at": aware(subscription.started_at),
        "expires_at": aware(subscription.expires_at),
        "active": is_active(subscription, now),
    }


def grant_existing(db, days: int = 7, now: datetime | None = None) -> int:
    """Give a plan to users who connected an exchange before plans existed.

    Only users with a connection and no subscription row at all are covered, so
    it runs safely on every start: everyone who connects later subscribed first.
    Works with a Session or a Connection. Returns how many users were covered.
    """
    now = now or datetime.now(timezone.utc)
    user_ids = db.execute(
        select(ExchangeConnection.user_id).distinct().where(
            ~exists().where(Subscription.user_id == ExchangeConnection.user_id))
    ).scalars().all()
    if user_ids:
        db.execute(insert(Subscription), [
            {"user_id": uid, "plan": "week", "started_at": now, "expires_at": plan_end(now, days)}
            for uid in user_ids])
    return len(user_ids)
