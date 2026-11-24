"""Start the bot worker:  python -m app.bot   (from the backend folder)."""

import logging
from threading import Thread

from app.exchanges.registry import CLIENTS

from app import models  # noqa: F401  (registers the tables)
from app.bot.engine import Engine
from app.database import Base, SessionLocal, engine
from app.subscriptions import grant_existing

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

if __name__ == "__main__":
    Base.metadata.create_all(bind=engine)
    with SessionLocal() as db:
        grant_existing(db)
        db.commit()
    try:
        for name, client in CLIENTS.items():
            if name != "Bybit":
                worker = Engine(client=client, venue_name=name)
                Thread(target=worker.run_forever, name=name, daemon=True).start()
        Engine().run_forever()
    except KeyboardInterrupt:
        logging.getLogger("sm7x.bot").info("Bot worker stopped.")
