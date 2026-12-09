"""Shared pieces for every exchange client."""

from dataclasses import dataclass
from datetime import datetime


class ExchangeError(Exception):
    """A problem the user can read and act on.

    status is the HTTP status our API answers with: 400 when the key is the
    problem, 502 when the exchange could not be reached or answered oddly.
    """

    def __init__(self, message: str, status: int = 400, code: int | str | None = None):
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code  # the exchange's own error code, when it sent one


@dataclass(frozen=True)
class KeyInfo:
    """What the exchange says about an API key."""

    can_trade: bool
    can_withdraw: bool
    can_transfer: bool
    expires_at: datetime | None  # None when the key does not expire
    # The exchange account the key belongs to (Bybit userID, BingX uid); None when the exchange does not say.
    account_uid: str | None = None
