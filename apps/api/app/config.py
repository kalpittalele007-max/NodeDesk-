from __future__ import annotations

from functools import lru_cache

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL, make_url


def normalize_database_url(value: str) -> URL:
    """Build a psycopg 3 URL from PostgreSQL/libpq URL spellings."""
    url = make_url(value)
    if url.drivername in {"postgres", "postgresql"}:
        return url.set(drivername="postgresql+psycopg")
    if url.drivername == "postgresql+psycopg":
        return url
    raise ValueError("DATABASE_URL must use PostgreSQL with psycopg 3")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    environment: str = "development"
    app_name: str = "NodeDesk API"
    api_version: str = "0.1.0"

    # Runtime connection: nodedesk_app (non-owner, no BYPASSRLS, DML only).
    database_url: str = (
        "postgresql+psycopg://nodedesk_app:nodedesk_app@localhost:5432/nodedesk"
    )
    # Bootstrap connection for migrations only.
    database_admin_url: str = "postgresql+psycopg://postgres:postgres@localhost:5432/nodedesk"

    redis_url: str = "redis://localhost:6379/0"

    jwt_secret: str = "dev-only-change-me"
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 60

    cors_origins: str = "http://localhost:3000"

    # Object storage interface (Phase 2).
    s3_endpoint_url: str = ""
    s3_bucket: str = ""
    s3_access_key_id: str = ""
    s3_secret_access_key: str = ""
    storage_backend: str = "local"          # local | s3
    storage_local_dir: str = "./storage"   # persistent path or a mounted disk; or use STORAGE_BACKEND=s3
    storage_signing_secret: str = ""        # defaults to jwt_secret when empty

    # LLM gateway (Phase 2). Model strings look like "openai/gpt-4o-mini".
    llm_default_model: str = "stub/echo"
    llm_timeout_seconds: float = 30.0
    llm_max_attempts: int = 2
    openai_api_key: str = ""
    anthropic_api_key: str = ""

    # Inbound webhook signing secrets (Phase 5 uses the Meta WhatsApp one).
    webhook_secret_meta_whatsapp: str = ""

    # Knowledge base / support agent (Phase 4).
    # stub = deterministic hashing embedder (offline, used by tests);
    # openai = text-embedding-3-small.
    embedding_provider: str = "stub"
    embedding_model: str = "text-embedding-3-small"
    knowledge_chunk_chars: int = 900
    knowledge_chunk_overlap: int = 120
    support_top_k: int = 5
    support_min_score: float = 0.0

    # WhatsApp Cloud API (Phase 5). Official Meta Cloud API only.
    meta_whatsapp_verify_token: str = ""
    meta_whatsapp_app_secret: str = ""
    meta_whatsapp_access_token: str = ""
    meta_whatsapp_phone_number_id: str = ""
    meta_whatsapp_api_version: str = "v20.0"
    whatsapp_service_window_hours: int = 24

    # Voice receptionist (Phase 7). The LiveKit worker authenticates to the API
    # with a shared service token (X-Service-Token), not a user session.
    voice_service_token: str = ""
    livekit_url: str = ""
    livekit_api_key: str = ""
    livekit_api_secret: str = ""
    voice_ttfa_target_ms: int = 800

    # Commercial readiness (Phase 10).
    billing_webhook_secret: str = ""       # HMAC secret for the billing webhook
    backup_dir: str = "/tmp/nodedesk-backups"
    # Deployment: RUN_MIGRATIONS=1 applies pending SQL migrations at startup
    # (needs DATABASE_ADMIN_URL). Render's free plan has no pre-deploy command.
    run_migrations: bool = False

    # Phase 11: key material for Fernet encryption of stored credentials.
    # Falls back to jwt_secret when empty; set a dedicated key in production.
    credential_key: str = ""

    @model_validator(mode="after")
    def _require_a_real_secret_in_production(self) -> "Settings":
        if self.environment.lower() in ("production", "prod"):
            if self.jwt_secret in ("", "dev-only-change-me"):
                raise ValueError("JWT_SECRET must be set to a long random value in production")
            if not self.database_admin_url:
                raise ValueError("DATABASE_ADMIN_URL is missing (needed by the migration step)")
        return self

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
