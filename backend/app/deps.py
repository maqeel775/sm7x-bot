"""Shared route dependencies."""

from datetime import datetime, timezone

from fastapi import Cookie, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import User, UserSession
from app.security import hash_token

SESSION_COOKIE = "sm7x_session"


def get_current_user(
    token: str | None = Cookie(default=None, alias=SESSION_COOKIE),
    db: Session = Depends(get_db),
) -> User:
    """Use as `user: User = Depends(get_current_user)` on any route that needs a login."""
    not_logged_in = HTTPException(status.HTTP_401_UNAUTHORIZED, "Not logged in.")
    if not token:
        raise not_logged_in

    user = db.scalar(
        select(User)
        .join(UserSession, UserSession.user_id == User.id)
        .where(
            UserSession.token_hash == hash_token(token),
            UserSession.expires_at > datetime.now(timezone.utc),
            User.is_active.is_(True),
        )
    )
    if user is None:
        raise not_logged_in
    return user
