"""Exchange routes: list, connect (save and verify an API key), account summary, disconnect."""

import json
import logging
from datetime import datetime, timezone
from app.bot.statistics import day_bounds, daily_stats

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app import key_guard
from app.crypto import KeyStoreError, decrypt, encrypt
from app.database import get_db
from app.deps import get_current_user
from app.exchanges import KNOWN_EXCHANGES, ExchangeError, bybit
from app.exchanges.registry import CLIENTS
from app.models import Bot, BotTrade, ExchangeConnection, User
from app.schemas.exchange import ExchangeConnectRequest, ExchangeOut

logger = logging.getLogger("uvicorn.error")

router = APIRouter(prefix="/exchanges", tags=["exchanges"])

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
    """Check the key with the exchange, then save it encrypted. Comes before the plan (since
    8 Dec 2026): the plan is chosen for the balance the bot reads from this account.

    A user has one exchange connection at a time. To use a different key or
    exchange, they disconnect the current one first. A key, or an exchange account, already
    connected to another SM7X account is refused (app.key_guard).
    """
    db.scalar(select(User.id).where(User.id == user.id).with_for_update())
    existing = db.scalar(select(ExchangeConnection).where(ExchangeConnection.user_id == user.id))
    if existing is not None:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"{existing.exchange_name} is already connected. Disconnect it first to connect a different key or exchange.",
        )
    if data.exchange_name not in KNOWN_EXCHANGES:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Unknown exchange.")
    client = CLIENTS.get(data.exchange_name)
    if client is None:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"{data.exchange_name} is not available yet. {' and '.join(CLIENTS)} can be connected now.",
        )

    try:
        in_use = key_guard.other_connection(db, data.exchange_name, data.api_key, user.id)
    except KeyStoreError:
        in_use = None
    if in_use is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, key_guard.KEY_IN_USE)

    secret = data.api_secret
    if data.exchange_name == "WEEX":
        if not data.passphrase or not data.transfers_disabled:
            raise HTTPException(400, "Enter the WEEX simulation key passphrase and confirm transfers are disabled.")
        secret = json.dumps([secret, data.passphrase])
    try:
        info = client.check_key(data.api_key, secret)
    except ExchangeError as error:
        raise HTTPException(error.status, error.message) from None

    # Rules for a bot key: it must be able to trade and must not be able to move money out.
    if info.can_withdraw:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "This key can withdraw funds, so it was not saved. Create a new key with Withdrawals turned off.",
        )
    if info.can_transfer and not getattr(client, "allows_transfer_keys", lambda: False)():
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "This key can transfer funds, so it was not saved. Create a new key with Transfers turned off.",
        )
    # Another key of an exchange account that is already connected elsewhere.
    account_uid = getattr(info, "account_uid", None)
    if account_uid and key_guard.other_connection(db, data.exchange_name, None, user.id, account_uid):
        raise HTTPException(status.HTTP_409_CONFLICT, key_guard.ACCOUNT_IN_USE)
    if not info.can_trade:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "This key is read-only, so the bot could not trade with it. Create a key with Read-Write and trading turned on.",
        )

    try:
        key_encrypted = encrypt(data.api_key)
        secret_encrypted = encrypt(secret)
    except KeyStoreError as error:
        logger.error("Cannot save exchange key: %s", error)
        raise HTTPException(
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            "The server is not set up to store keys yet (EXCHANGE_ENCRYPTION_KEY is missing).",
        ) from None

    connection = ExchangeConnection(user_id=user.id, exchange_name=data.exchange_name)
    db.add(connection)
    connection.api_key_hint = data.api_key[-4:]
    connection.api_key_encrypted = key_encrypted
    connection.api_secret_encrypted = secret_encrypted
    connection.expires_at = info.expires_at
    connection.account_uid = account_uid
    connection.verified_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(connection)
    return connection


@router.get("/{connection_id}/summary")
def exchange_summary(
    connection_id: int,
    day_start: int | None = Query(default=None, description="Legacy parameter; ignored. Daily stats use 00:00 UTC."),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Live figures from the exchange: account, balance, positions, today's profit and trades.

    The server defines today as the UTC calendar day, regardless of browser time.
    """
    connection = db.scalar(
        select(ExchangeConnection).where(
            ExchangeConnection.id == connection_id,
            ExchangeConnection.user_id == user.id,
        )
    )
    if connection is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Exchange connection not found.")
    client = CLIENTS.get(connection.exchange_name)
    if client is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"{connection.exchange_name} is not available yet.")

    # The server owns the UTC day. Ignore old clients' local-midnight parameter.
    start, _ = day_bounds()
    day_start = int(start.timestamp()*1000)

    try:
        api_key = decrypt(connection.api_key_encrypted)
        api_secret = decrypt(connection.api_secret_encrypted)
    except KeyStoreError as error:
        logger.error("Cannot read exchange key %s: %s", connection.id, error)
        raise HTTPException(
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            "The saved key cannot be read on this server. Disconnect and connect the exchange again.",
        ) from None

    try:
        # Positions, profit and trade counts cover only what the bot opened (from
        # bot_trades); positions the user opens by hand on the exchange are left out.
        summary = client.account_summary(api_key, api_secret, day_start, history=False)
    except ExchangeError as error:
        # A failed live read is reported as a gateway problem (502); the message says
        # whether the key or Bybit is at fault.
        raise HTTPException(error.status if error.status >= 500 else 502, error.message) from None
    bot_open = db.scalars(select(BotTrade).where(
        BotTrade.user_id == user.id, BotTrade.exchange_name == connection.exchange_name,
        BotTrade.status.in_(("open", "closing")))).all()
    mine = {(t.symbol, t.side) for t in bot_open}
    if summary.get("positions") is not None:
        summary["positions"] = [p for p in summary["positions"] if (p["symbol"], p["side"]) in mine]
        summary["unrealised_pnl"] = round(sum(p["unrealised_pnl"] for p in summary["positions"]), 2)
    else:
        summary["unrealised_pnl"] = None
    today = daily_stats(db, user.id, exchange_name=connection.exchange_name)
    summary['today'] = today
    summary["trades_today"] = today['trades']
    summary["profit_today"] = today['pnl']
    summary["figures_cover"] = "bot"
    summary["connection_id"] = connection.id
    return summary


@router.delete("/{connection_id}", status_code=status.HTTP_204_NO_CONTENT)
def disconnect_exchange(
    connection_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Delete the saved key. Only the owner can remove a connection.

    Refused while the bot is running or still has open positions: without the key
    it could not close them.
    """
    db.scalar(select(User.id).where(User.id == user.id).with_for_update())
    bot = db.scalar(select(Bot).where(Bot.user_id == user.id))
    active = db.scalar(select(func.count()).select_from(BotTrade)
                       .where(BotTrade.user_id == user.id, BotTrade.status.in_(("pending", "open", "closing")))) or 0
    if (bot is not None and bot.status in ("running", "stopping")) or active:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Stop the bot and wait for its open positions to close before disconnecting.",
        )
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
