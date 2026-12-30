import logging
from types import SimpleNamespace

import pytest

from app.services import readiness


CHECK_ORDER = ["database", "schema_migrations", "tables", "roles", "functions"]
_CREDENTIALS = (
    "postgresql://alice:url-password@db.example failed; "
    "password=dsn-password token='token-value'"
)


class _PostgresError(Exception):
    def __init__(self, sqlstate):
        self.sqlstate = sqlstate
        self.diag = SimpleNamespace(
            sqlstate=sqlstate,
            message_primary=f"simulated PostgreSQL failure: {_CREDENTIALS}",
        )


class _QueryError(Exception):
    def __init__(self, check):
        self.orig = _PostgresError("08006" if check == "database" else "42P01")


class _Result:
    def __init__(self, rows=()):
        self.rows = rows

    def __iter__(self):
        return iter(self.rows)


class _Session:
    def __init__(self, fail_at=None):
        self.fail_at = fail_at
        self.queries = []
        self.rollback_count = 0

    def execute(self, query):
        statement = str(query)
        if statement == "select 1":
            check = "database"
        elif "schema_migrations" in statement:
            check = "schema_migrations"
        elif "information_schema.tables" in statement:
            check = "tables"
        elif "pg_roles" in statement:
            check = "roles"
        elif "pg_proc" in statement:
            check = "functions"
        else:
            raise AssertionError(f"unexpected readiness query: {statement}")

        self.queries.append(check)
        if check == self.fail_at:
            raise _QueryError(check)
        if check == "schema_migrations":
            return _Result((version,) for version in readiness.expected_migrations())
        if check == "tables":
            return _Result((name,) for name in readiness.REQUIRED_TABLES)
        if check == "roles":
            return _Result((name,) for name in readiness.REQUIRED_ROLES)
        if check == "functions":
            return _Result((name,) for name in readiness.REQUIRED_FUNCTIONS)
        return _Result()

    def rollback(self):
        self.rollback_count += 1


@pytest.mark.parametrize("failed_check", CHECK_ORDER)
def test_each_failed_database_check_is_reported_and_recovered(failed_check, caplog):
    session = _Session(fail_at=failed_check)
    caplog.set_level(logging.WARNING, logger="nodedesk.api.readiness")

    report = readiness.check(session)  # type: ignore[arg-type]

    assert report["ready"] is False
    assert report["status"] == "not_ready"
    assert report["checks"]["database"] is (failed_check != "database")
    assert session.rollback_count == 1

    failed_index = CHECK_ORDER.index(failed_check)
    expected_queries = (
        ["database"] if failed_check == "database" else CHECK_ORDER
    )
    assert session.queries == expected_queries

    if failed_check != "database":
        checks = report["checks"]
        if failed_check == "schema_migrations":
            assert checks["schema_migrations"] is False
            assert checks["migrations"]["pending"] == readiness.expected_migrations()
        else:
            assert checks["schema_migrations"] is True
            assert checks["migrations"]["pending"] == []

        assert checks["tables"]["missing"] == (
            readiness.REQUIRED_TABLES if failed_check == "tables" else []
        )
        assert checks["roles"]["missing"] == (
            readiness.REQUIRED_ROLES if failed_check == "roles" else []
        )
        assert checks["functions"]["missing"] == (
            readiness.REQUIRED_FUNCTIONS if failed_check == "functions" else []
        )

        # Each failed query must be followed by the remaining independent checks.
        assert session.queries[failed_index + 1:] == CHECK_ORDER[failed_index + 1:]

    failed_log = next(
        record
        for record in caplog.records
        if (
            getattr(record, "check", None) == failed_check
            or (
                failed_check == "database"
                and record.getMessage() == "database readiness connection failed"
            )
        )
    )
    assert failed_log.sqlstate == ("08006" if failed_check == "database" else "42P01")
    # Raw database messages and credentials must never enter the logs.
    assert "url-password" not in caplog.text
    assert "dsn-password" not in caplog.text
    assert "token-value" not in caplog.text
    assert "simulated PostgreSQL failure" not in caplog.text


def test_all_existing_readiness_checks_report_ready():
    session = _Session()

    report = readiness.check(session)  # type: ignore[arg-type]

    checks = report["checks"]
    migrations = readiness.expected_migrations()
    assert report["ready"] is True
    assert report["status"] == "ready"
    assert checks["database"] is True
    assert checks["schema_migrations"] is True
    assert checks["migrations"] == {
        "expected": len(migrations),
        "applied": len(migrations),
        "pending": [],
    }
    assert checks["tables"]["missing"] == []
    assert checks["roles"]["missing"] == []
    assert checks["functions"]["missing"] == []
    assert session.queries == CHECK_ORDER
    assert session.rollback_count == 0
