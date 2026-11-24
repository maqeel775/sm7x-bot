"""SM7X backend entry point.

Run from the backend folder:
    uvicorn app.main:app --reload --reload-dir app --port 8000
"""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app import models  # noqa: F401  (registers the tables)
from app.config import settings
from app.database import Base, SessionLocal, engine
from app.routers import auth, bot, exchanges, health, subscription
from app.subscriptions import grant_existing

logger = logging.getLogger("uvicorn.error")


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Create any missing tables when the server starts.
    try:
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            covered = grant_existing(db)
            db.commit()
        if covered:
            logger.info("Gave a 1-week plan to %s user(s) connected before plans existed.", covered)
    except Exception as error:
        logger.error("Could not prepare database tables: %s", str(error).strip().splitlines()[0])
    yield


app = FastAPI(title=settings.app_name, debug=settings.debug, lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Every route starts with /api, which is what the Vue frontend calls.
app.include_router(health.router, prefix="/api")
app.include_router(auth.router, prefix="/api")
app.include_router(exchanges.router, prefix="/api")
app.include_router(bot.router, prefix="/api")
app.include_router(subscription.router, prefix="/api")
