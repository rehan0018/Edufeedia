"""
Redis-backed Idempotency-Key Guard for retry-sensitive mutation endpoints.
Prevents duplicate side effects when clients retry timed-out POST requests.
"""

import json
import re
from typing import Any, Dict, Optional, Tuple

from fastapi import HTTPException, status

from app.core.redis_client import redis_client

_KEY_RE = re.compile(r"^[A-Za-z0-9._\-:]{8,128}$")
DEFAULT_TTL_SECONDS = 86400  # 24 hours
LOCK_TTL_SECONDS = 30


def _storage_key(scope: str, user_id: str, idempotency_key: str) -> str:
    return f"idemp:{scope}:{user_id}:{idempotency_key}"


def validate_idempotency_key(raw_key: Optional[str]) -> Optional[str]:
    if raw_key is None or raw_key.strip() == "":
        return None
    cleaned = raw_key.strip()
    if not _KEY_RE.match(cleaned):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid Idempotency-Key format. Use 8-128 alphanumeric, '.', '_', '-', or ':' characters.",
        )
    return cleaned


def begin_idempotent_operation(
    scope: str,
    user_id: str,
    raw_key: Optional[str],
    lock_ttl_seconds: int = LOCK_TTL_SECONDS,
) -> Tuple[Optional[str], Optional[Dict[str, Any]]]:
    """
    Checks whether an operation with this Idempotency-Key was already completed or is in flight.
    Returns (cache_key, cached_response_payload):
      - (None, None) when no Idempotency-Key header was supplied.
      - (cache_key, None) when this caller owns the lock and should execute the mutation.
      - (cache_key, payload) when a previously completed response should be replayed.
    Raises 409 Conflict if another identical request is currently executing.
    """
    key = validate_idempotency_key(raw_key)
    if key is None:
        return None, None

    skey = _storage_key(scope, user_id, key)
    existing = redis_client.get(skey)
    if existing:
        if existing == "__IN_FLIGHT__":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="An identical request with this Idempotency-Key is already in progress.",
            )
        try:
            return skey, json.loads(existing)
        except Exception:
            pass

    acquired = redis_client.set_nx(skey, "__IN_FLIGHT__", ex=lock_ttl_seconds)
    if not acquired:
        existing = redis_client.get(skey)
        if existing and existing != "__IN_FLIGHT__":
            try:
                return skey, json.loads(existing)
            except Exception:
                pass
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An identical request with this Idempotency-Key is already in progress.",
        )
    return skey, None


def complete_idempotent_operation(
    cache_key: Optional[str],
    payload: Dict[str, Any],
    ttl_seconds: int = DEFAULT_TTL_SECONDS,
) -> None:
    if not cache_key:
        return
    redis_client.setex(cache_key, ttl_seconds, json.dumps(payload, default=str))


def abort_idempotent_operation(cache_key: Optional[str]) -> None:
    if not cache_key:
        return
    redis_client.delete(cache_key)
