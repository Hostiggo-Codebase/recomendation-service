import hmac
import time
from collections import Counter
from uuid import UUID

import jwt
from fastapi import HTTPException, Query, Request

from app.config import settings

_window = [0]
_hits: Counter[str] = Counter()


def _rate_limited(ip: str) -> bool:
    # shortcut: per-process counter, move to Redis if this ever runs more than one replica.
    minute = int(time.time() // 60)
    if _window[0] != minute:
        _window[0] = minute
        _hits.clear()
    _hits[ip] += 1
    return _hits[ip] > settings.anonymous_requests_per_minute


def current_user(
    request: Request,
    user_id: UUID | None = Query(None, description="Only honoured with the service token"),
) -> str | None:
    """
    Who the results are for, or None for an anonymous visitor.

    - Website server: `Bearer <service token>`; it has already verified `user_id`.
    - Mobile app: `Bearer <Supabase access token>`; the user comes from the token.
    - No header: anonymous. Gets general results only (listings are public anyway).
    """
    header = request.headers.get("authorization", "")
    token = header[7:].strip() if header[:7].lower() == "bearer " else ""

    if token and hmac.compare_digest(token.encode(), settings.recommendation_service_token.encode()):
        return str(user_id) if user_id else None

    # Railway's proxy sets X-Real-IP; a client can't override it.
    ip = request.headers.get("x-real-ip") or (request.client.host if request.client else "unknown")
    if _rate_limited(ip):
        raise HTTPException(429, "Too many requests", headers={"Retry-After": "60"})
    if not header:
        return None

    try:
        claims = jwt.decode(token, settings.supabase_jwt_secret, algorithms=["HS256"], audience="authenticated")
        return str(UUID(claims["sub"]))
    except (jwt.PyJWTError, KeyError, ValueError, TypeError):
        raise HTTPException(401, "Invalid or expired token")
