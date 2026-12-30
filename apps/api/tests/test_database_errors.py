import asyncio

from fastapi import Request
from sqlalchemy.exc import DBAPIError

from app.main import database_error_handler


def test_database_connection_errors_are_service_unavailable():
    class ConnectionFailure(Exception):
        sqlstate = "08006"

    request = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/",
            "headers": [],
            "query_string": b"",
            "server": ("test", 80),
            "client": ("test", 1),
            "scheme": "http",
            "http_version": "1.1",
        }
    )
    error = DBAPIError(None, None, ConnectionFailure())

    response = asyncio.run(database_error_handler(request, error))

    assert response.status_code == 503
