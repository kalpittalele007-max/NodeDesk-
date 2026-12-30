from __future__ import annotations

import json
import logging
import time

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DBAPIError

from .config import get_settings
from .routers import (
    agency,
    approvals,
    commercial,
    compliance,
    audit,
    auth,
    business_brain,
    exceptions,
    files,
    health,
    invoices,
    knowledge,
    leads,
    monitor,
    organizations,
    support,
    usage,
    voice,
    whatsapp,
    workflows,
    webhooks,
    workspaces,
)

settings = get_settings()


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(record.created)),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for key in ("method", "path", "status", "duration_ms"):
            if hasattr(record, key):
                payload[key] = getattr(record, key)
        return json.dumps(payload)


def configure_logging() -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(logging.INFO)


configure_logging()
logger = logging.getLogger("nodedesk.api")

app = FastAPI(title=settings.app_name, version=settings.api_version)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def log_requests(request: Request, call_next):
    started = time.perf_counter()
    response = await call_next(request)
    logger.info(
        "request",
        extra={
            "method": request.method,
            "path": request.url.path,
            "status": response.status_code,
            "duration_ms": round((time.perf_counter() - started) * 1000, 2),
        },
    )
    return response


@app.exception_handler(DBAPIError)
async def database_error_handler(request: Request, exc: DBAPIError) -> JSONResponse:
    """Translate Postgres errors into honest HTTP responses.

    A row-level security violation (42501) must read as a permission problem,
    never as a server error, and must never leak the other tenant's data.
    """
    sqlstate = getattr(exc.orig, "sqlstate", None)
    if sqlstate == "42501":
        return JSONResponse(status_code=403, content={"detail": "You do not have permission to perform this action"})
    if sqlstate == "23505":
        return JSONResponse(status_code=409, content={"detail": "That record already exists"})
    if sqlstate == "23503":
        return JSONResponse(status_code=404, content={"detail": "Related record not found"})
    if sqlstate == "42501" or sqlstate == "28P01":
        return JSONResponse(status_code=403, content={"detail": "Not permitted"})
    logger.exception("database error", exc_info=exc)
    return JSONResponse(status_code=500, content={"detail": "Database error"})


@app.exception_handler(Exception)
async def unhandled_error_handler(request: Request, exc: Exception) -> JSONResponse:
    logger.exception("unhandled error", exc_info=exc)
    return JSONResponse(status_code=500, content={"detail": "Internal server error"})


app.include_router(health.router)
app.include_router(auth.router)
app.include_router(organizations.router)
app.include_router(workspaces.router)
app.include_router(approvals.router)
app.include_router(business_brain.router)
app.include_router(exceptions.router)
app.include_router(usage.router)
# whatsapp.router MUST come before the generic /webhooks/{provider} router
app.include_router(whatsapp.router)
app.include_router(webhooks.router)
app.include_router(files.router)
app.include_router(audit.router)
app.include_router(invoices.router)
app.include_router(knowledge.router)
app.include_router(support.router)
app.include_router(leads.router)
app.include_router(monitor.router)
app.include_router(voice.router)
app.include_router(agency.router)
app.include_router(workflows.router)
app.include_router(commercial.router)
app.include_router(compliance.router)


@app.get("/")
def root() -> dict:
    return {"service": settings.app_name, "version": settings.api_version, "docs": "/docs"}
