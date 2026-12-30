import logging
from types import SimpleNamespace

from app.services import readiness


def test_readiness_rolls_back_and_redacts_postgres_diagnostics(caplog):
    class PostgresError(Exception):
        sqlstate = "42P01"
        diag = SimpleNamespace(
            sqlstate="42P01",
            message_primary=(
                "connection to postgresql://alice:db-password@db.example failed; "
                "password=db-password"
            ),
        )

    class QueryError(Exception):
        orig = PostgresError()

    class Result:
        def __init__(self, rows=()):
            self.rows = rows

        def __iter__(self):
            return iter(self.rows)

    class Session:
        rolled_back = 0

        def execute(self, query):
            statement = str(query)
            if statement == "select 1":
                return Result()
            if "schema_migrations" in statement:
                raise QueryError()
            if "information_schema.tables" in statement:
                return Result((name,) for name in readiness.REQUIRED_TABLES)
            if "pg_roles" in statement:
                return Result((name,) for name in readiness.REQUIRED_ROLES)
            if "pg_proc" in statement:
                return Result((name,) for name in readiness.REQUIRED_FUNCTIONS)
            raise AssertionError(f"unexpected readiness query: {statement}")

        def rollback(self):
            self.rolled_back += 1

    session = Session()
    caplog.set_level(logging.WARNING, logger="nodedesk.api.readiness")

    report = readiness.check(session)  # type: ignore[arg-type]

    assert report["ready"] is False
    assert report["checks"]["schema_migrations"] is False
    assert report["checks"]["tables"]["missing"] == []
    assert report["checks"]["roles"]["missing"] == []
    assert report["checks"]["functions"]["missing"] == []
    assert session.rolled_back == 1

    record = next(
        record for record in caplog.records
        if getattr(record, "check", None) == "schema_migrations"
    )
    assert record.sqlstate == "42P01"
    assert "db-password" not in record.database_reason
    assert "[redacted]" in record.database_reason
