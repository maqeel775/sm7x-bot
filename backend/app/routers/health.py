"""Health check: is the API up, and can it reach PostgreSQL?"""

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from app.config import settings
from app.database import check_connection

router = APIRouter(tags=["health"])


@router.get("/health")
def health():
    try:
        check_connection()
    except Exception as error:  # any failure means the database is not usable
        body = {"status": "degraded", "database": "down"}
        if settings.debug:
            # First line only, and only in debug mode.
            body["database_error"] = str(error).strip().splitlines()[0]
        return JSONResponse(status_code=503, content=body)
    return {"status": "ok", "database": "ok"}
