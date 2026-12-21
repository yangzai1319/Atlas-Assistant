"""Authentication helpers for REST and WebSocket endpoints."""

from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

import jwt
from fastapi import Depends, HTTPException, Query, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.config import Settings

bearer_scheme = HTTPBearer(auto_error=False)


def issue_device_token(
    settings: Settings,
    device_id: str,
    device_name: str,
    expires_days: int = 30,
) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": device_id,
        "name": device_name,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(days=expires_days)).timestamp()),
        "jti": secrets.token_hex(12),
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm="HS256")


def verify_bearer_token(settings: Settings, raw_token: str | None) -> dict[str, Any]:
    if not raw_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing authentication token",
        )
    if settings.allow_dev_token and hmac.compare_digest(raw_token, settings.dev_token):
        return {"sub": "dev-client", "name": "Local Developer Client", "mode": "dev"}
    try:
        decoded = jwt.decode(raw_token, settings.jwt_secret, algorithms=["HS256"])
        return decoded
    except jwt.PyJWTError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Invalid authentication token: {exc}",
        ) from exc


def sign_approval_token(settings: Settings, draft_id: str, version: int, actor: str) -> str:
    """Create a deterministic HMAC proof binding user approval to a specific draft version."""
    msg = f"{draft_id}:v{version}:{actor}".encode("utf-8")
    return hmac.new(settings.jwt_secret.encode("utf-8"), msg, hashlib.sha256).hexdigest()


def verify_approval_token(
    settings: Settings,
    token: str,
    draft_id: str,
    version: int,
    actor: str,
) -> bool:
    expected = sign_approval_token(settings, draft_id, version, actor)
    return hmac.compare_digest(token, expected)


def get_current_actor(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    token_query: str | None = Query(default=None, alias="token"),
) -> dict[str, Any]:
    settings: Settings = request.app.state.settings
    raw = credentials.credentials if credentials else token_query
    return verify_bearer_token(settings, raw)
