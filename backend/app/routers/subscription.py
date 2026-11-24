"""Subscription routes: see the plans and the current plan, and subscribe."""

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import subscriptions
from app.database import get_db
from app.deps import get_current_user
from app.models import Subscription, User

router = APIRouter(prefix="/subscription", tags=["subscription"])


class SubscribeRequest(BaseModel):
    plan: str


@router.get("")
def get_subscription(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return {"plans": subscriptions.plan_list(),
            "subscription": subscriptions.describe(subscriptions.current(db, user.id))}


@router.post("", status_code=status.HTTP_201_CREATED)
def subscribe(data: SubscribeRequest, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    plan = subscriptions.PLANS_BY_ID.get(data.plan)
    if plan is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Unknown plan.")
    if not plan["available"]:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"The {plan['name']} plan is coming soon.")

    db.scalar(select(User.id).where(User.id == user.id).with_for_update())
    now = datetime.now(timezone.utc)
    subscription = subscriptions.current(db, user.id)
    if subscriptions.is_active(subscription, now):
        ends = subscriptions.aware(subscription.expires_at)
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"Your plan is already active until {ends:%d %b %Y, %H:%M} UTC.")
    if subscription is None:
        subscription = Subscription(user_id=user.id)
        db.add(subscription)
    subscription.plan, subscription.started_at = plan["id"], now
    subscription.expires_at = subscriptions.plan_end(now, plan["days"])
    db.commit()
    db.refresh(subscription)
    return {"plans": subscriptions.plan_list(now), "subscription": subscriptions.describe(subscription, now)}
