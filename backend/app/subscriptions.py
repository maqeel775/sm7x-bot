"""Subscription plans and the checks that use them.

Order since 8 Dec 2026: connect an exchange first, then choose a plan, then start the bot.
The bot reads the futures balance of the connected account, so the plan always matches it:
- a free first week for users who have not traded with the bot yet,
- paid plans by balance, each trading at most up to its balance limit. Until online payment
  exists the user activates them on the Exchanges page without paying (owner, 9 Dec 2026), so a
  user whose plan ended can renew it; support can still grant plans with python -m app.plan_admin.
Every plan needs at least MIN_BALANCE USDT. When a plan ends the worker stops the bot.
"""

from datetime import datetime, timedelta, timezone

from sqlalchemy import exists, select

from app.models import BotTrade, Subscription

MIN_BALANCE = 1_000  # USDT of futures balance needed for any plan (owner, 8 Dec: $1,000)

# Paid tiers: (id, balance limit in USDT or None for no limit, price for 1 week, 2 weeks, 1 month).
# Owner, 8 Dec 2026: the cheapest plan is $20; every other plan and length costs more.
TIERS = [
    ("t2", 2_000, 20, 35, 55),
    ("t5", 5_000, 25, 45, 69),
    ("t10", 10_000, 29, 55, 79),
    ("t25", 25_000, 49, 89, 135),
    ("t50", 50_000, 89, 159, 245),
    ("t100", 100_000, 159, 279, 439),
    ("vip", None, 259, 459, 719),
]
PERIODS = (("week", "1 week", 7), ("2weeks", "2 weeks", 14), ("month", "1 month", 30))


def tier_label(limit: int | None) -> str:
    if limit == TIERS[0][1]:  # the smallest plan starts at the minimum balance, not at $0
        return f"${MIN_BALANCE:,} – ${limit:,}"
    return f"Up to ${limit:,}" if limit else "Above $100,000"


PLANS = [{"id": "week", "name": "Free week", "days": 7, "price": "Free", "usd": 0, "max_balance": None,
          "trial": True, "available": True}]
for _id, _limit, *_prices in TIERS:
    for (_period, _label, _days), _usd in zip(PERIODS, _prices):
        PLANS.append({"id": f"{_id}_{_period}", "tier": _id, "period": _period,
                      "name": f"{tier_label(_limit)} · {_label}", "days": _days, "price": f"${_usd}",
                      "usd": _usd, "max_balance": _limit, "trial": False, "available": True})
PLANS_BY_ID = {plan["id"]: plan for plan in PLANS}

NO_EXCHANGE = "Connect your exchange first. The bot reads your futures balance to show the plan for it."
NO_PLAN = "Choose a plan on the Exchanges page to start the bot."
PLAN_ENDED = "Your plan has ended. Choose a plan on the Exchanges page to start the bot again."
TRIAL_USED = "The free week is for accounts that have not traded with the bot yet. Choose a paid plan."
PAID_BY_SUPPORT = "Paid plans are activated by SM7X support. Contact support to pay and activate this plan."


def below_minimum(equity: float) -> str:
    return (f"Your futures balance is ${equity:,.0f}. The bot needs at least ${MIN_BALANCE:,} "
            f"to trade. Add funds, then choose a plan.")


def wrong_tier(equity: float) -> str:
    tier = tier_for(equity)
    limit = next(limit for _id, limit, *_ in TIERS if _id == tier)
    return (f"Your futures balance is ${equity:,.0f}, so your plan is {tier_label(limit)}. "
            f"Choose one of its lengths.")


def tier_for(equity: float | None) -> str | None:
    """The smallest paid tier whose limit covers this balance (None below the minimum or unknown)."""
    if equity is None or equity < MIN_BALANCE:
        return None
    for tier, limit, *_ in TIERS:
        if limit is None or equity <= limit:
            return tier
    return None


def trial_open(db, user_id: int) -> bool:
    """The free week is for users the bot has not traded for yet."""
    return not db.scalar(select(exists().where(BotTrade.user_id == user_id)))


def eligible(plan: dict, equity: float | None, trial: bool) -> bool:
    if equity is None or equity < MIN_BALANCE:
        return False
    if plan["trial"]:
        return trial
    # Owner, 9 Dec 2026: only the tier of the user's balance, not a smaller or a bigger one.
    return plan.get("tier") == tier_for(equity)


def balance_cap(db, user_id: int, now: datetime | None = None) -> float | None:
    """The balance the bot trades with at most under the user's active plan (None = no limit)."""
    subscription = active(db, user_id, now)
    if subscription is None:
        return None
    return PLANS_BY_ID.get(subscription.plan, {}).get("max_balance")


def plan_end(start: datetime, days: int) -> datetime:
    """Plans end exactly at 00:00 UTC, when the UTC date changes.

    The end is the first 00:00 UTC at or after start + days, so a plan always
    lasts at least its full length: a 1-week plan bought on 24 Nov at 16:57 UTC
    ends on 2 Dec at 00:00 UTC.
    """
    end = aware(start).astimezone(timezone.utc) + timedelta(days=days)
    midnight = end.replace(hour=0, minute=0, second=0, microsecond=0)
    return midnight if midnight == end else midnight + timedelta(days=1)


def plan_list(now: datetime | None = None, equity: float | None = None, trial: bool = True) -> list[dict]:
    """The plans, each with the exact end it would have if bought now and whether this balance fits it."""
    now = now or datetime.now(timezone.utc)
    recommended = tier_for(equity)
    return [{**plan, "ends_at": plan_end(now, plan["days"]), "eligible": eligible(plan, equity, trial),
             "recommended": recommended is not None and plan.get("tier") == recommended} for plan in PLANS]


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
        "max_balance": plan.get("max_balance"),
        "started_at": aware(subscription.started_at),
        "expires_at": aware(subscription.expires_at),
        "active": is_active(subscription, now),
    }
