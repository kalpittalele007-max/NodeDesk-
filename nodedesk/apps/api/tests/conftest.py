"""Test bootstrap.

Starts an embedded PostgreSQL (pgserver), creates a throwaway database, applies
the SQL migrations with the bootstrap role and points the API at the runtime
role (nodedesk_app). The runtime role is the only one the app ever uses.
"""
from __future__ import annotations

import os
import pathlib
import subprocess
import sys

import pgserver

API_ROOT = pathlib.Path(__file__).resolve().parents[1]
PGDATA = os.environ.get("NODEDESK_TEST_PGDATA", "/tmp/nodedesk-test-pg")

_server = pgserver.get_server(PGDATA)
_server.psql("drop database if exists nodedesk_test;")
_server.psql("create database nodedesk_test;")

os.environ["DATABASE_ADMIN_URL"] = f"postgresql+psycopg://postgres@/nodedesk_test?host={PGDATA}"
os.environ["DATABASE_URL"] = (
    f"postgresql+psycopg://nodedesk_app:nodedesk_app@/nodedesk_test?host={PGDATA}"
)
os.environ["JWT_SECRET"] = "test-secret"
os.environ["ENVIRONMENT"] = "test"
os.environ["WEBHOOK_SECRET_META_WHATSAPP"] = "test-webhook-secret"
os.environ["STORAGE_BACKEND"] = "local"
os.environ["STORAGE_LOCAL_DIR"] = "/tmp/nodedesk-test-storage"
os.environ["LLM_DEFAULT_MODEL"] = "stub/echo"
os.environ["META_WHATSAPP_VERIFY_TOKEN"] = "test-verify-token"
os.environ["META_WHATSAPP_APP_SECRET"] = "test-app-secret"
os.environ["VOICE_SERVICE_TOKEN"] = "test-service-token"
os.environ["BILLING_WEBHOOK_SECRET"] = "test-billing-secret"

subprocess.run([sys.executable, "scripts/migrate.py"], cwd=API_ROOT, check=True)

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402


@pytest.fixture(scope="session")
def client() -> TestClient:
    return TestClient(app)
