"""PostgreSQL connection (SQLAlchemy)."""

from collections.abc import Generator

from sqlalchemy import create_engine, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import settings

# pool_pre_ping checks a connection is still alive before using it,
# so the app recovers by itself if PostgreSQL restarts.
engine = create_engine(settings.database_url, pool_pre_ping=True)

SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


class Base(DeclarativeBase):
    """Every table model inherits from this."""


def get_db() -> Generator[Session, None, None]:
    """Gives each request its own database session and closes it afterwards."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def check_connection() -> None:
    """Raises an error if PostgreSQL cannot be reached."""
    with engine.connect() as connection:
        connection.execute(text("SELECT 1"))
