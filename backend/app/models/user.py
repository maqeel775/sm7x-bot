"""The users table."""

from datetime import datetime

from sqlalchemy import DateTime, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class User(Base):
    __tablename__ = "users"

    # Internal row number, used only inside the database.
    id: Mapped[int] = mapped_column(primary_key=True)
    # Public unique account ID shown to the user, e.g. SM7X-8F3K2QPW.
    account_id: Mapped[str] = mapped_column(String(20), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(80))
    # Always stored in lower case, one account per email.
    email: Mapped[str] = mapped_column(String(254), unique=True, index=True)
    # Argon2 hash of the password. The password itself is never stored.
    password_hash: Mapped[str] = mapped_column(String(255))
    is_active: Mapped[bool] = mapped_column(default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
