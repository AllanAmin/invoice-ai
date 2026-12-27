"""Starting point of the API."""
import logging

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.config import settings
from app.db import engine, redis_client
from app.routers import auth, crosscheck, documents, invoices

app = FastAPI(title="Invoice AI", version="0.1.0")
app.include_router(auth.router)
app.include_router(documents.router)
app.include_router(crosscheck.router)
app.include_router(invoices.router)


@app.middleware("http")
async def limit_request_size(request: Request, call_next):
    """Refuse a huge upload before it fills the disk."""
    if "chunked" in request.headers.get("transfer-encoding", "").lower():
        return JSONResponse({"detail": "Content-Length is required"}, 411)
    if int(request.headers.get("content-length") or 0) > settings.max_request_mb * 1024 * 1024:
        return JSONResponse({"detail": f"Upload at most {settings.max_request_mb} MB at once"}, 413)
    return await call_next(request)


@app.get("/api/health", tags=["system"])
def health():
    """Is the API able to reach the database and Redis?"""
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        redis_client.ping()
    except Exception:
        logging.exception("Health check failed")
        raise HTTPException(503, "Database or Redis is not reachable") from None
    return {"status": "ok"}
