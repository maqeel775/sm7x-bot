"""Account routes: register, login, who am I, logout."""

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Cookie, Depends, HTTPException, Response, status
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.deps import SESSION_COOKIE, get_current_user
from app.models import ExchangeConnection, User, UserSession
from app.schemas.auth import LoginRequest, RegisterRequest, UserOut
from app.security import (
    DUMMY_PASSWORD_HASH,
    hash_password,
    hash_token,
    new_account_id,
    new_session_token,
    verify_password,
)

router = APIRouter(prefix="/auth", tags=["auth"])

EMAIL_TAKEN = "An account with this email already exists."
WRONG_LOGIN = "Wrong email or password."


@router.post("/register", response_model=UserOut, status_code=status.HTTP_201_CREATED)
def register(data: RegisterRequest, db: Session = Depends(get_db)):
    """Create an account: save the user with a hashed password and a unique account ID."""
    if db.scalar(select(User.id).where(User.email == data.email)):
        raise HTTPException(status.HTTP_409_CONFLICT, EMAIL_TAKEN)

    password_hash = hash_password(data.password)

    # The account ID is random, so a clash is extremely unlikely. If one happens,
    # the database rejects it and we try again with a new ID.
    for _ in range(5):
        user = User(
            account_id=new_account_id(),
            name=data.name,
            email=data.email,
            password_hash=password_hash,
        )
        db.add(user)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            # Someone registered the same email at the same moment.
            if db.scalar(select(User.id).where(User.email == data.email)):
                raise HTTPException(status.HTTP_409_CONFLICT, EMAIL_TAKEN)
            continue
        db.refresh(user)
        return user

    raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, "Could not create the account. Try again.")


@router.post("/login", response_model=UserOut)
def login(data: LoginRequest, response: Response, db: Session = Depends(get_db)):
    """Check email and password, then start a session kept in an httpOnly cookie."""
    user = db.scalar(select(User).where(User.email == data.email))

    # Always run one password check, so unknown emails are not faster to reject.
    password_ok = verify_password(data.password, user.password_hash if user else DUMMY_PASSWORD_HASH)
    if user is None or not password_ok:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, WRONG_LOGIN)
    if not user.is_active:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "This account is disabled.")

    now = datetime.now(timezone.utc)
    lifetime = timedelta(days=settings.session_days)

    # Tidy up this user's expired sessions, then add the new one.
    db.execute(delete(UserSession).where(UserSession.user_id == user.id, UserSession.expires_at <= now))
    token = new_session_token()
    db.add(UserSession(user_id=user.id, token_hash=hash_token(token), expires_at=now + lifetime))
    db.commit()

    response.set_cookie(
        key=SESSION_COOKIE,
        value=token,
        max_age=int(lifetime.total_seconds()),
        httponly=True,  # page scripts cannot read it
        secure=settings.session_cookie_secure,
        samesite="lax",
        path="/",
    )
    return user


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(get_current_user)):
    """The logged-in user, or 401 if there is no valid session."""
    return user


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(
    response: Response,
    token: str | None = Cookie(default=None, alias=SESSION_COOKIE),
    db: Session = Depends(get_db),
):
    """End the session: remove it from the database and clear the cookie.

    Logging out also disconnects every exchange: the user's saved API keys are
    deleted, so they must be pasted again after the next login.
    """
    if token:
        token_hash = hash_token(token)
        user_id = db.scalar(select(UserSession.user_id).where(UserSession.token_hash == token_hash))
        if user_id is not None:
            db.execute(delete(ExchangeConnection).where(ExchangeConnection.user_id == user_id))
        db.execute(delete(UserSession).where(UserSession.token_hash == token_hash))
        db.commit()
    response.delete_cookie(SESSION_COOKIE, path="/")
