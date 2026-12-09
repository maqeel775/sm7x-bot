"""The exchange_connections table: one saved API key per user and exchange."""

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class ExchangeConnection(Base):
    __tablename__ = "exchange_connections"
    __table_args__ = (UniqueConstraint("user_id", "exchange_name", name="uq_exchange_per_user"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    exchange_name: Mapped[str] = mapped_column(String(20))
    # Last 4 characters of the API key, so the user can tell keys apart.
    api_key_hint: Mapped[str] = mapped_column(String(8))
    # Key and secret, encrypted (see app/crypto.py). Never stored as plain text.
    api_key_encrypted: Mapped[str] = mapped_column(Text)
    api_secret_encrypted: Mapped[str] = mapped_column(Text)
    # The exchange account the key belongs to (Bybit userID, BingX uid), so one exchange
    # account is connected to one SM7X account only (app.key_guard). None for WEEX.
    account_uid: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    # When the exchange says the key stops working, if it does.
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Last time the exchange confirmed the key works.
    verified_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
