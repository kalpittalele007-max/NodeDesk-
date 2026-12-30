"""Worker database access.

The worker connects with the same runtime role the API uses (nodedesk_app).
Outbox / webhook / job tables are platform infrastructure and are readable by
that role; tenant business tables stay protected by RLS.
"""
from __future__ import annotations

import os

from sqlalchemy import create_engine
from sqlalchemy.engine import make_url

DATABASE_URL = os.environ.get("DATABASE_URL")
if not DATABASE_URL:
    raise RuntimeError(
        "DATABASE_URL is not set — the worker connects with the same runtime role as the API "
        "(postgresql+psycopg://nodedesk_app:<password>@<host>:5432/<database>)"
    )

database_url = make_url(DATABASE_URL)
if database_url.drivername in {"postgres", "postgresql"}:
    database_url = database_url.set(drivername="postgresql+psycopg")
elif database_url.drivername != "postgresql+psycopg":
    raise ValueError("DATABASE_URL must use PostgreSQL with psycopg 3")

engine = create_engine(database_url, pool_pre_ping=True, future=True)
