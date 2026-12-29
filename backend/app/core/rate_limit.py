"""
Reusable FastAPI rate-limiting dependencies backed by Redis atomic Lua scripts.
Returns HTTP 429 with a standard Retry-After header when quota is exceeded.
"""

from typing import Callable

from fastapi import HTTPException, Request, status

from app.core.redis_client import redis_client


def make_rate_limit(bucket: str, max_requests: int, window_seconds: int) -> Callable:
    """Creates a FastAPI dependency that rate-limits callers per IP (or forwarded client IP)."""
    def _enforce(request: Request) -> None:
        client_ip = request.client.host if request.client else "unknown"
        key = f"{bucket}:ip:{client_ip}"
        if not redis_client.check_rate_limit(key, max_requests=max_requests, window_seconds=window_seconds):
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Rate limit exceeded. Please wait briefly before retrying.",
                headers={"Retry-After": str(window_seconds)},
            )
    return _enforce
