"""Exchange routes: list, connect (save and verify an API key), disconnect."""

import logging
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.crypto import KeyStoreError, encrypt
from app.database import get_db
from app.deps import get_current_user
from app.exchanges import KNOWN_EXCHANGES, ExchangeError, bybit
from app.models import ExchangeConnection, User
from app.schemas.exchange import ExchangeConnectRequest, ExchangeOut

logger = logging.getLogger("uvicorn.error")

router = APIRouter(prefix="/exchanges", tags=["exchanges"])

# Exchanges that can be connected today. Add a client module here to enable one.
CLIENTS = {bybit.NAME: bybit}


@router.get("", response_model=list[ExchangeOut])
def list_exchanges(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """The logged-in user's connected exchanges."""
    return db.scalars(
        select(ExchangeConnection).where(ExchangeConnection.user_id == user.id).order_by(ExchangeConnection.id)
    ).all()


@router.post("", response_model=ExchangeOut, status_code=status.HTTP_201_CREATED)
def connect_exchange(
    data: ExchangeConnectRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Check the key with the exchange, then save it encrypted.

    Connecting the same exchange again replaces the saved key.
    """
    if data.exchange_name not in KNOWN_EXCHANGES:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Unknown exchange.")
    client = CLIENTS.get(data.exchange_name)
    if client is None:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"{data.exchange_name} is not available yet. {' and '.join(CLIENTS)} can be connected now.",
        )

    try:
        info = client.check_key(data.api_key, data.api_secret)
    except ExchangeError as error:
        raise HTTPException(error.status, error.message) from None

    # Rules for a bot key: it must be able to trade and must not be able to move money out.
    if info.can_withdraw:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "This key can withdraw funds, so it was not saved. Create a new key with Withdrawals turned off.",
        )
    if info.can_transfer:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "This key can transfer funds, so it was not saved. Create a new key with Transfers turned off.",
        )
    if not info.can_trade:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "This key is read-only, so the bot could not trade with it. Create a key with Read-Write and trading turned on.",
        )

    try:
        key_encrypted = encrypt(data.api_key)
        secret_encrypted = encrypt(data.api_secret)
    except KeyStoreError as error:
        logger.error("Cannot save exchange key: %s", error)
        raise HTTPException(
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            "The server is not set up to store keys yet (EXCHANGE_ENCRYPTION_KEY is missing).",
        ) from None

    connection = db.scalar(
        select(ExchangeConnection).where(
            ExchangeConnection.user_id == user.id,
            ExchangeConnection.exchange_name == data.exchange_name,
        )
    )
    if connection is None:
        connection = ExchangeConnection(user_id=user.id, exchange_name=data.exchange_name)
        db.add(connection)
    connection.api_key_hint = data.api_key[-4:]
    connection.api_key_encrypted = key_encrypted
    connection.api_secret_encrypted = secret_encrypted
    connection.expires_at = info.expires_at
    connection.verified_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(connection)
    return connection


@router.delete("/{connection_id}", status_code=status.HTTP_204_NO_CONTENT)
def disconnect_exchange(
    connection_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Delete the saved key. Only the owner can remove a connection."""
    removed = db.execute(
        delete(ExchangeConnection).where(
            ExchangeConnection.id == connection_id,
            ExchangeConnection.user_id == user.id,
        )
    )
    db.commit()
    if removed.rowcount == 0:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Exchange connection not found.")
    return Response(status_code=status.HTTP_204_NO_CONTENT)
