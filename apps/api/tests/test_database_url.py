import pytest

from app.config import normalize_database_url


def test_render_postgres_url_uses_psycopg_and_preserves_connection_options():
    url = normalize_database_url(
        "postgres://nodedesk_app:p%40ss@db.example:5432/nodedesk?sslmode=require"
    )

    assert url.drivername == "postgresql+psycopg"
    assert url.username == "nodedesk_app"
    assert url.password == "p@ss"
    assert url.host == "db.example"
    assert url.database == "nodedesk"
    assert url.query["sslmode"] == "require"


def test_psycopg_url_is_not_rewritten():
    url = normalize_database_url(
        "postgresql+psycopg://nodedesk_app:secret@localhost/nodedesk"
    )

    assert url.drivername == "postgresql+psycopg"


def test_non_postgresql_database_url_is_rejected():
    with pytest.raises(ValueError, match="PostgreSQL"):
        normalize_database_url("sqlite:///nodedesk.db")
