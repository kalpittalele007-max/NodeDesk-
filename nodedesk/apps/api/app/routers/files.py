from __future__ import annotations

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response

from ..services import storage

router = APIRouter(tags=["files"])


@router.get("/files/{token}")
def download_file(token: str) -> Response:
    """Serve an object through a signed, expiring token (no session needed)."""
    verified = storage.verify_object_token(token)
    if verified is None:
        raise HTTPException(status_code=401, detail="Invalid or expired link")
    key, content_type = verified
    try:
        data = storage.get_storage().get(key)
    except storage.StorageError:
        raise HTTPException(status_code=404, detail="File not found")
    return Response(content=data, media_type=content_type)
