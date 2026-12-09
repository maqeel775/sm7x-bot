"""Subscription routes: the plans for the connected account's balance, the current plan, and subscribing."""

import time
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import subscriptions
from app.crypto import KeyStoreError, decrypt
from app.database import get_db
from app.deps import get_current_user
from app.exchanges import ExchangeError
from app.exchanges.registry import CLIENTS
from app.models import ExchangeConnection, Subscription, User

router = APIRouter(prefix="/subscription", tags=["subscription"])

BALANCE_REUSE_SECONDS = 30
_balances: dict[int, tuple[float, float]] = {}  # connection id -> (read at, equity)


class SubscribeRequest(BaseModel):
    plan: str


def account_balance(db, user_id: int) -> tuple[ExchangeConnection | None, float | None, str | None]:
    """The connected account's futures balance (equity, USDT), read from the exchange.
    Returns (connection, equity, error); equity is None when there is no connection or it failed."""
    connection = db.scalar(select(ExchangeConnection).where(ExchangeConnection.user_id == user_id))
    if connection is None:
        return None, None, None
    read_at, equity = _balances.get(connection.id, (0.0, None))
    if equity is not None and time.time() - read_at < BALANCE_REUSE_SECONDS:
        return connection, equity, None
    try:
        key, secret = decrypt(connection.api_key_encrypted), decrypt(connection.api_secret_encrypted)
        equity, _ = CLIENTS[connection.exchange_name].trading_balance(key, secret)
    except KeyStoreError:
        return connection, None, "The saved key cannot be read on this server. Disconnect and connect the exchange again."
    except (ExchangeError, KeyError) as error:
        return connection, None, (f"{connection.exchange_name} did not return your balance"
                                  + (f": {error.message}" if isinstance(error, ExchangeError) else ".")
                                  + " Refresh the page to try again.")
    _balances[connection.id] = (time.time(), equity)
    return connection, equity, None


def _state(db, user_id: int, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    connection, equity, error = account_balance(db, user_id)
    trial = subscriptions.trial_open(db, user_id)
    subscription = subscriptions.describe(subscriptions.current(db, user_id), now)
    cap = subscription["max_balance"] if subscription and subscription["active"] else None
    return {
        "plans": subscriptions.plan_list(now, equity, trial),
        "subscription": subscription,
        "trial_available": trial,
        "account": {
            "connected": connection is not None,
            "exchange": connection.exchange_name if connection else None,
            "equity": equity,
            "error": error,
            "minimum": subscriptions.MIN_BALANCE,
            "recommended_tier": subscriptions.tier_for(equity),
            "over_limit": bool(cap and equity is not None and equity > cap),
        },
    }


@router.get("")
def get_subscription(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return _state(db, user.id)


@router.post("", status_code=status.HTTP_201_CREATED)
def subscribe(data: SubscribeRequest, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    plan = subscriptions.PLANS_BY_ID.get(data.plan)
    if plan is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Unknown plan.")

    db.scalar(select(User.id).where(User.id == user.id).with_for_update())
    now = datetime.now(timezone.utc)
    subscription = subscriptions.current(db, user.id)
    if subscriptions.is_active(subscription, now):
        ends = subscriptions.aware(subscription.expires_at)
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"Your plan is already active until {ends:%d %b %Y, %H:%M} UTC.")
    if not plan["available"]:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, subscriptions.PAID_BY_SUPPORT)
    connection, equity, error = account_balance(db, user.id)
    if connection is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, subscriptions.NO_EXCHANGE)
    if equity is None:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, error or "Your balance could not be read. Try again.")
    if equity < subscriptions.MIN_BALANCE:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, subscriptions.below_minimum(equity))
    if plan["trial"] and not subscriptions.trial_open(db, user.id):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, subscriptions.TRIAL_USED)
    if not plan["trial"] and not subscriptions.eligible(plan, equity, trial=False):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, subscriptions.above_limit(equity, plan))
    if subscription is None:
        subscription = Subscription(user_id=user.id)
        db.add(subscription)
    subscription.plan, subscription.started_at = plan["id"], now
    subscription.expires_at = subscriptions.plan_end(now, plan["days"])
    db.commit()
    db.refresh(subscription)
    return _state(db, user.id, now)
