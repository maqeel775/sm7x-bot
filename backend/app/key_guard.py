"""One exchange API key belongs to one SM7X account (owner, 9 Dec 2026).

A key connected to one dashboard cannot be connected to another, whether or not its bot
is running. Keys are stored encrypted with a random nonce, so the saved keys of the same
exchange are decrypted and compared (a handful of rows).
"""

from sqlalchemy import select

from app.crypto import KeyStoreError, decrypt
from app.models import ExchangeConnection

KEY_IN_USE = ("This API key is already connected to another SM7X account. One key can be used by one "
              "account only: create a new key on the exchange, or disconnect it from the other account first.")
KEY_SHARED = ("This API key is also connected to another SM7X account, so the bot cannot start here. "
              "Disconnect it and connect a key of your own.")


def other_connection(db, exchange_name: str, api_key: str, user_id: int) -> ExchangeConnection | None:
    """Another user's connection that uses this API key on this exchange, the earliest first."""
    rows = db.scalars(select(ExchangeConnection)
                      .where(ExchangeConnection.exchange_name == exchange_name,
                             ExchangeConnection.user_id != user_id)
                      .order_by(ExchangeConnection.id)).all()
    wanted = api_key.strip()
    for row in rows:
        try:
            if decrypt(row.api_key_encrypted).strip() == wanted:
                return row
        except KeyStoreError:
            continue
    return None
