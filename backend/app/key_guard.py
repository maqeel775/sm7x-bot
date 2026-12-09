"""One exchange account belongs to one SM7X account (owner, 9 Dec 2026).

An API key connected to one dashboard cannot be connected to another, whether or not its
bot is running, and neither can another key of the same exchange account (its UID: Bybit
userID, BingX uid; WEEX simulation has no UID, so there only the key is compared).
Keys are stored encrypted with a random nonce, so the saved keys of the same exchange are
decrypted and compared (a handful of rows).
"""

from sqlalchemy import select

from app.crypto import KeyStoreError, decrypt
from app.models import ExchangeConnection

KEY_IN_USE = ("This API key is already connected to another SM7X account. One key can be used by one "
              "account only: create a new key on the exchange, or disconnect it from the other account first.")
ACCOUNT_IN_USE = ("This exchange account is already connected to another SM7X account. One exchange account "
                  "can be used by one SM7X account only. Disconnect it from the other account first.")
KEY_SHARED = ("This exchange account is also connected to another SM7X account, so the bot cannot start here. "
              "Disconnect it and connect an exchange account of your own.")


def other_connection(db, exchange_name: str, api_key: str | None, user_id: int,
                     account_uid: str | None = None) -> ExchangeConnection | None:
    """Another user's connection on this exchange with the same API key or the same
    exchange account (UID), the earliest first."""
    rows = db.scalars(select(ExchangeConnection)
                      .where(ExchangeConnection.exchange_name == exchange_name,
                             ExchangeConnection.user_id != user_id)
                      .order_by(ExchangeConnection.id)).all()
    wanted = (api_key or "").strip()
    for row in rows:
        if account_uid and row.account_uid == account_uid:
            return row
        if not wanted:
            continue
        try:
            if decrypt(row.api_key_encrypted).strip() == wanted:
                return row
        except KeyStoreError:
            continue
    return None
