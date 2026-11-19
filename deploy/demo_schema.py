"""Initialize the isolated Demo trading tables before starting its API or worker."""
from sqlalchemy import inspect, text

from app.database import engine
from app.models import Bot, BotEvent, BotTrade, ExchangeConnection

with engine.begin() as connection:
    connection.execute(text("CREATE SCHEMA IF NOT EXISTS sm7x_demo"))
    if connection.scalar(text("SELECT current_schema()")) != "sm7x_demo":
        raise RuntimeError("Demo database search path is incorrect")
    for model in (Bot, BotTrade, BotEvent, ExchangeConnection):
        table = model.__table__
        if not inspect(connection).has_table(table.name, schema="sm7x_demo"):
            table.create(connection)
