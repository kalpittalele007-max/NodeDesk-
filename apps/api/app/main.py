from __future__ import annotations

import contextvars
import json
import logging
import time
import uuid
from contextlib import asynccontextmanager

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


# Correlation id for the request being served (set by the middleware below).
_request_id: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="-")

LOG_EXTRA_KEYS = (
    "method", "path", "status", "duration_ms", "request_id",
    "sqlstate", "error_type", "exception", "applied", "skipped",
)


def current_request_id() -> str:
    return _request_id.get()


class JsonFormatter(logging.Formatter):
    """One JSON line per log record, with the exception and its traceback.

    Never receives secrets: the request logger records only the method, the
    path, the status and the duration — no headers, no bodies, no URLs.
    """

    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(record.created)),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for key in LOG_EXTRA_KEYS:
            value = getattr(record, key, None)
            if value is not None:
                payload[key] = value
        if record.exc_info:
            exc_type = record.exc_info[0]
            payload.setdefault("exception", exc_type.__name__ if exc_type else "Exception")
            payload["traceback"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


def configure_logging() -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(logging.INFO)


configure_logging()
logger = logging.getLogger("nodedesk.api")

@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Before serving: apply pending migrations (RUN_MIGRATIONS=1), then prove
    the schema is installed. Both raise, so a misconfigured database stops the
    process instead of answering /health on an empty schema."""
    from .startup import run_migrations, verify_schema_ready

    if settings.run_migrations:
        run_migrations()
    verify_schema_ready()
    yield


app = FastAPI(title=settings.app_name, version=settings.api_version, lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def log_requests(request: Request, call_next):
    request_id = request.headers.get("x-request-id") or uuid.uuid4().hex[:16]
    token = _request_id.set(request_id)
    started = time.perf_counter()
    try:
        response = await call_next(request)
    except Exception:
        logger.exception(
            "request failed",
            extra={"method": request.method, "path": request.url.path,
                   "request_id": request_id, "error_type": "unhandled"},
        )
        _request_id.reset(token)
        raise
    response.headers["X-Request-ID"] = request_id
    logger.info(
        "request",
        extra={
            "method": request.method,
            "path": request.url.path,
            "status": response.status_code,
            "duration_ms": round((time.perf_counter() - started) * 1000, 2),
            "request_id": request_id,
        },
    )
    _request_id.reset(token)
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
    if sqlstate == "28P01" or (isinstance(sqlstate, str) and sqlstate.startswith("08")):
        return JSONResponse(status_code=503, content={"detail": "Database unavailable"})
    logger.exception(
        "database error",
        extra={
            "request_id": current_request_id(),
            "sqlstate": sqlstate,
            "error_type": type(exc).__name__,
            "method": request.method,
            "path": request.url.path,
        },
    )
    return JSONResponse(status_code=500, content={"detail": "Database error"})


@app.exception_handler(Exception)
async def unhandled_error_handler(request: Request, exc: Exception) -> JSONResponse:
    logger.exception(
        "unhandled error",
        extra={"request_id": current_request_id(), "error_type": type(exc).__name__,
               "method": request.method, "path": request.url.path},
    )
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
