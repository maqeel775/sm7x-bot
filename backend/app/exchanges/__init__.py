"""Exchange clients. One module per exchange."""

from app.exchanges.base import ExchangeError, KeyInfo

# Every exchange the app knows by name. The frontend shows the same list.
KNOWN_EXCHANGES = ("Bybit", "WEEX", "BingX")

__all__ = ["KNOWN_EXCHANGES", "ExchangeError", "KeyInfo"]
