"""Initialize the isolated Demo trading tables before starting its API or worker."""
from sqlalchemy import inspect, text
from sqlalchemy.orm import Session

from app.bot.exit_reasons import relabel_unknown_closes
from app.database import engine
from app.models import Bot, BotEvent, BotTrade, ExchangeConnection, Subscription

with engine.begin() as connection:
    connection.execute(text("CREATE SCHEMA IF NOT EXISTS sm7x_demo"))
    if connection.scalar(text("SELECT current_schema()")) != "sm7x_demo":
        raise RuntimeError("Demo database search path is incorrect")
    for model in (Bot, BotTrade, BotEvent, ExchangeConnection, Subscription):
        table = model.__table__
        if not inspect(connection).has_table(table.name, schema="sm7x_demo"):
            table.create(connection)
    if connection.scalar(text("""
        SELECT data_type = 'integer' FROM information_schema.columns
        WHERE table_schema='sm7x_demo' AND table_name='bot_trades' AND column_name='leverage'
    """)):
        connection.execute(text("ALTER TABLE sm7x_demo.bot_trades ALTER COLUMN leverage TYPE double precision"))
    # 9 Dec 2026: the exchange account of a key, for the one-account-per-exchange-account check.
    connection.execute(text("ALTER TABLE sm7x_demo.exchange_connections ADD COLUMN IF NOT EXISTS account_uid varchar(40)"))
    connection.execute(text("CREATE INDEX IF NOT EXISTS ix_exchange_connections_account_uid "
                            "ON sm7x_demo.exchange_connections (account_uid)"))
    # BingX/WEEX closes were once all labelled "closed on exchange"; infer stop loss / take profit.
    with Session(bind=connection) as session:
        relabel_unknown_closes(session)
        session.commit()
