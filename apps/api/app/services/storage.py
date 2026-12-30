"""Object storage interface: bytes go to the backend, metadata to Postgres.

A local filesystem backend is used for development and tests; an S3-compatible
backend is selected with STORAGE_BACKEND=s3. Downloads use a signed token with
a short expiry — never a permanent public URL.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import time
import uuid

from sqlalchemy import text
from sqlalchemy.orm import Session

from ..config import get_settings


class StorageError(Exception):
    pass


class LocalStorage:
    name = "local"

    def __init__(self, root: str):
        self.root = root

    def _path(self, key: str) -> str:
        return os.path.join(self.root, key)

    def put(self, key: str, data: bytes, content_type: str) -> None:
        path = self._path(key)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as fh:
            fh.write(data)

    def get(self, key: str) -> bytes:
        try:
            with open(self._path(key), "rb") as fh:
                return fh.read()
        except FileNotFoundError as exc:
            raise StorageError("object not found") from exc

    def delete(self, key: str) -> None:
        try:
            os.remove(self._path(key))
        except FileNotFoundError:
            pass


class S3Storage:
    """S3-compatible backend. Requires boto3 and the S3_* settings."""

    name = "s3"

    def __init__(self) -> None:
        settings = get_settings()
        try:
            import boto3  # type: ignore
        except ImportError as exc:  # pragma: no cover - optional dependency
            raise StorageError("boto3 is required for STORAGE_BACKEND=s3") from exc
        self.bucket = settings.s3_bucket
        self.client = boto3.client(
            "s3",
            endpoint_url=settings.s3_endpoint_url or None,
            aws_access_key_id=settings.s3_access_key_id or None,
            aws_secret_access_key=settings.s3_secret_access_key or None,
        )

    def put(self, key: str, data: bytes, content_type: str) -> None:
        self.client.put_object(Bucket=self.bucket, Key=key, Body=data, ContentType=content_type)

    def get(self, key: str) -> bytes:
        return self.client.get_object(Bucket=self.bucket, Key=key)["Body"].read()

    def delete(self, key: str) -> None:
        self.client.delete_object(Bucket=self.bucket, Key=key)


def get_storage():
    settings = get_settings()
    if settings.storage_backend == "s3":
        return S3Storage()
    return LocalStorage(settings.storage_local_dir)


def _signing_secret() -> str:
    settings = get_settings()
    return settings.storage_signing_secret or settings.jwt_secret


def make_key(organization_id: str, workspace_id: str, filename: str) -> str:
    safe = "".join(ch for ch in filename if ch.isalnum() or ch in "._-")[:80] or "file"
    return f"{organization_id}/{workspace_id}/{uuid.uuid4().hex}-{safe}"


def sign_object_token(key: str, content_type: str = "application/octet-stream",
                      expires_in: int = 300) -> str:
    exp = int(time.time()) + expires_in
    payload = f"{key}\n{content_type}\n{exp}"
    sig = hmac.new(_signing_secret().encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return base64.urlsafe_b64encode(f"{payload}\n{sig}".encode("utf-8")).decode("utf-8")


def verify_object_token(token: str) -> tuple[str, str] | None:
    """Return (storage key, content type) when the token is authentic and unexpired."""
    try:
        decoded = base64.urlsafe_b64decode(token.encode("utf-8")).decode("utf-8")
        parts = decoded.split("\n")
        if len(parts) != 4:
            return None
        key, content_type, exp, sig = parts
        payload = f"{key}\n{content_type}\n{exp}"
        expected = hmac.new(_signing_secret().encode("utf-8"), payload.encode("utf-8"),
                            hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, sig):
            return None
        if int(exp) < int(time.time()):
            return None
        return key, content_type
    except Exception:
        return None


def store_object(
    session: Session,
    *,
    organization_id: str,
    workspace_id: str,
    filename: str,
    data: bytes,
    content_type: str,
    uploaded_by: str | None = None,
) -> dict:
    key = make_key(organization_id, workspace_id, filename)
    get_storage().put(key, data, content_type)
    checksum = hashlib.sha256(data).hexdigest()
    row = session.execute(
        text(
            "insert into public.stored_objects "
            "(organization_id, workspace_id, storage_key, content_type, size_bytes, checksum_sha256, uploaded_by) "
            "values (:org, :ws, :key, :ct, :size, :sum, :by) returning *"
        ),
        {
            "org": str(organization_id),
            "ws": str(workspace_id),
            "key": key,
            "ct": content_type,
            "size": len(data),
            "sum": checksum,
            "by": str(uploaded_by) if uploaded_by else None,
        },
    ).mappings().one()
    return dict(row)


def read_object(session: Session, object_id: str) -> tuple[bytes, str]:
    row = session.execute(
        text("select * from public.stored_objects where id = :id"), {"id": str(object_id)}
    ).mappings().first()
    if row is None:
        raise StorageError("object not found")
    return get_storage().get(row["storage_key"]), row["content_type"]
