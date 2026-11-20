"""Bot tables: one bot per user, every trade it makes, an event log, and Telegram links.

Everything the bot decides or does is recorded here, so there is a full history.
"""

from datetime import datetime

from sqlalchemy import JSON, DateTime, Float, ForeignKey, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class Bot(Base):
    """The user's bot. status: running, stopping (no new trades) or stopped."""

    __tablename__ = "bots"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), unique=True)
    status: Mapped[str] = mapped_column(String(12), default="stopped")
    # When stopping: close open positions now (True) or let them finish by TP, SL or the time limit.
    close_positions: Mapped[bool] = mapped_column(default=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    stopped_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_error_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Last day (YYYY-MM-DD, bot time zone) a daily summary was sent for.
    last_summary_date: Mapped[str | None] = mapped_column(String(10), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class BotTrade(Base):
    """One position the bot opened. status: open, closing or closed."""

    __tablename__ = "bot_trades"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    exchange_name: Mapped[str] = mapped_column(String(20))
    network: Mapped[str] = mapped_column(String(20))  # main site, testnet, demo trading
    symbol: Mapped[str] = mapped_column(String(30), index=True)
    side: Mapped[str] = mapped_column(String(4))  # Buy = long, Sell = short
    qty: Mapped[float] = mapped_column(Float)
    leverage: Mapped[float] = mapped_column(Float)
    margin: Mapped[float] = mapped_column(Float)  # USDT put up for the position
    entry_price: Mapped[float] = mapped_column(Float)
    take_profit: Mapped[float] = mapped_column(Float)
    stop_loss: Mapped[float] = mapped_column(Float)
    exit_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    pnl: Mapped[float | None] = mapped_column(Float, nullable=True)  # realised, USDT, after fees
    status: Mapped[str] = mapped_column(String(10), default="open", index=True)
    exit_reason: Mapped[str | None] = mapped_column(String(30), nullable=True)
    order_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    order_link_id: Mapped[str] = mapped_column(String(40), unique=True)
    close_checks: Mapped[int] = mapped_column(Integer, default=0)
    signal: Mapped[dict] = mapped_column(JSON, default=dict)  # the indicator values that triggered it
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class BotEvent(Base):
    """Log of everything the bot did: signals, orders, closes, errors, Telegram messages."""

    __tablename__ = "bot_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=True)
    kind: Mapped[str] = mapped_column(String(30), index=True)
    level: Mapped[str] = mapped_column(String(10), default="info")  # info, warning, error
    message: Mapped[str] = mapped_column(Text)
    data: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)


class TelegramLink(Base):
    """Which Telegram chat gets a user's notifications."""

    __tablename__ = "telegram_links"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), unique=True)
    chat_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    telegram_username: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # One-time code in the t.me link the user opens; cleared once linked.
    link_code: Mapped[str | None] = mapped_column(String(64), unique=True, nullable=True)
    code_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    linked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
