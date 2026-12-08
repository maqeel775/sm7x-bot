"""Activate or show a user's plan by hand (SM7X support, until online payment exists).

On the server:
    sudo docker compose -f deploy/compose.yml exec api python -m app.plan_admin show USER_ID
    sudo docker compose -f deploy/compose.yml exec api python -m app.plan_admin grant USER_ID PLAN_ID [DAYS]

PLAN_ID is one of app.subscriptions.PLANS (e.g. t25_week, t25_2weeks, t25_month). DAYS defaults to the plan's length.
A plan that is still active is extended from its current end; otherwise it starts now.
"""

import sys
from datetime import datetime, timedelta, timezone

from app import models  # noqa: F401  (registers the tables)
from app import subscriptions
from app.database import SessionLocal
from app.models import Subscription


def show(db, user_id: int) -> str:
    data = subscriptions.describe(subscriptions.current(db, user_id))
    return f"user {user_id}: {data}" if data else f"user {user_id}: no plan"


def grant(db, user_id: int, plan_id: str, days: int | None = None, now: datetime | None = None) -> Subscription:
    plan = subscriptions.PLANS_BY_ID.get(plan_id)
    if plan is None:
        raise SystemExit(f"Unknown plan {plan_id!r}. Plans: {', '.join(subscriptions.PLANS_BY_ID)}")
    now = now or datetime.now(timezone.utc)
    row = subscriptions.current(db, user_id)
    if row is None:
        row = Subscription(user_id=user_id)
        db.add(row)
    start = subscriptions.aware(row.expires_at) if row.expires_at and subscriptions.is_active(row, now) else now
    if start == now:
        row.started_at = now
    row.plan = plan_id
    row.expires_at = subscriptions.plan_end(start, days or plan["days"])
    db.commit()
    return row


if __name__ == "__main__":
    args = sys.argv[1:]
    with SessionLocal() as db:
        if len(args) == 2 and args[0] == "show":
            print(show(db, int(args[1])))
        elif len(args) in (3, 4) and args[0] == "grant":
            grant(db, int(args[1]), args[2], int(args[3]) if len(args) == 4 else None)
            print(show(db, int(args[1])))
        else:
            raise SystemExit(__doc__)
