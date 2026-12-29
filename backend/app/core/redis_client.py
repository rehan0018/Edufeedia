import json
import logging
import os
import re
import threading
import time
from typing import Any, Dict, Optional, Tuple
from urllib.parse import urlparse

logger = logging.getLogger("edufeedia.redis")

# Atomic fixed-window rate limiter Lua script: increments and sets EXPIRE only on creation.
_RATE_LIMIT_LUA = """
local current = redis.call('INCR', KEYS[1])
if current == 1 then
    redis.call('EXPIRE', KEYS[1], tonumber(ARGV[1]))
end
return current
"""


def _redact_redis_url(url: str) -> str:
    """Strips credentials from Redis URL before logging."""
    try:
        parsed = urlparse(url)
        host = parsed.hostname or "unknown"
        port = f":{parsed.port}" if parsed.port else ""
        path = parsed.path or ""
        return f"{parsed.scheme}://{host}{port}{path}"
    except Exception:
        return "<redacted>"


class RedisClient:
    """
    Thread-safe Redis client wrapper with connection timeouts, atomic rate limiting,
    SCAN-based pattern deletion, and TTL-honoring in-memory fallback (strictly disabled
    in production and staging).
    """
    _instance = None
    _redis = None
    # Stores key -> (value, expires_at_monotonic_or_None)
    _local_store: Dict[str, Tuple[str, Optional[float]]] = {}
    _local_lock = threading.Lock()

    @classmethod
    def get_client(cls):
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def __init__(self):
        self._redis = None
        self._last_connect_attempt = 0.0
        self._connect_if_needed(initial=True)

    @staticmethod
    def _env() -> str:
        return os.getenv("ENVIRONMENT", "production").lower()

    @classmethod
    def _is_strict_env(cls) -> bool:
        return cls._env() in ("production", "staging")

    def _connect_if_needed(self, initial: bool = False) -> None:
        if self._redis is not None:
            return
        now = time.monotonic()
        if not initial and (now - self._last_connect_attempt) < 5.0:
            return
        self._last_connect_attempt = now

        redis_url = os.getenv("REDIS_URL")
        env = self._env()
        is_production = (env == "production")

        if redis_url:
            try:
                import redis
                r = redis.from_url(
                    redis_url,
                    decode_responses=True,
                    socket_connect_timeout=2,
                    socket_timeout=2,
                    health_check_interval=30,
                )
                r.ping()
                self._redis = r
                logger.info(f"Connected to Redis at {_redact_redis_url(redis_url)}")
            except Exception as e:
                if is_production:
                    logger.critical(f"[CRITICAL: Production Redis Connection Failed]: {e}")
                    raise RuntimeError(
                        f"Critical Infrastructure Failure: Redis unreachable in production ({e})."
                    )
                logger.warning(f"Redis unavailable ({_redact_redis_url(redis_url)}): {e}")
                self._redis = None
        elif is_production:
            raise RuntimeError("Critical: Production environment requires REDIS_URL.")

    def _purge_if_expired(self, key: str) -> None:
        entry = self._local_store.get(key)
        if entry is None:
            return
        _, exp = entry
        if exp is not None and time.monotonic() >= exp:
            self._local_store.pop(key, None)

    def _local_get(self, key: str) -> Optional[str]:
        self._purge_if_expired(key)
        entry = self._local_store.get(key)
        return entry[0] if entry is not None else None

    def _local_set(self, key: str, value: str, ex: Optional[int] = None) -> None:
        exp = (time.monotonic() + ex) if (ex is not None and ex > 0) else None
        self._local_store[key] = (str(value), exp)

    def _ensure_fallback_allowed(self, op: str) -> None:
        if self._is_strict_env():
            raise RuntimeError(
                f"Redis unavailable in {self._env()} environment during {op}; in-memory fallback is disabled."
            )

    def set(self, key: str, value: str, ex: Optional[int] = None) -> bool:
        self._connect_if_needed()
        if self._redis:
            try:
                return bool(self._redis.set(key, value, ex=ex))
            except Exception as e:
                logger.error(f"Redis set failed: {e}")
                self._redis = None
                if self._is_strict_env():
                    raise RuntimeError(f"Redis operation failed: {e}")
        self._ensure_fallback_allowed("set")
        self._local_set(key, value, ex=ex)
        return True

    def setex(self, key: str, seconds: int, value: str) -> bool:
        return self.set(key, value, ex=seconds)

    def set_nx(self, key: str, value: str, ex: Optional[int] = None) -> bool:
        """Atomically sets key only if it does not already exist (used for locks/idempotency)."""
        self._connect_if_needed()
        if self._redis:
            try:
                return bool(self._redis.set(key, value, ex=ex, nx=True))
            except Exception as e:
                logger.error(f"Redis set_nx failed: {e}")
                self._redis = None
                if self._is_strict_env():
                    raise RuntimeError(f"Redis operation failed: {e}")
        self._ensure_fallback_allowed("set_nx")
        with self._local_lock:
            self._purge_if_expired(key)
            if key in self._local_store:
                return False
            self._local_set(key, value, ex=ex)
            return True

    def get_json(self, key: str) -> Optional[Any]:
        """Cache-aside JSON read helper with hit/miss telemetry."""
        try:
            raw = self.get(key)
        except Exception:
            raw = None
        if raw is None:
            try:
                from app.core.metrics import metrics_registry
                metrics_registry.record_cache_miss()
            except Exception:
                pass
            return None
        try:
            val = json.loads(raw)
            try:
                from app.core.metrics import metrics_registry
                metrics_registry.record_cache_hit()
            except Exception:
                pass
            return val
        except Exception:
            return None

    def set_json(self, key: str, value: Any, ttl_seconds: int = 60) -> bool:
        """Cache-aside JSON write helper with explicit TTL."""
        try:
            serialized = json.dumps(value, default=str)
            return self.set(key, serialized, ex=max(1, ttl_seconds))
        except Exception:
            return False

    def invalidate_cache(self, prefix: str) -> int:
        """Invalidates all cached entries under a logical prefix using SCAN."""
        pattern = prefix if prefix.endswith("*") else f"{prefix}*"
        try:
            return self.delete_pattern(pattern)
        except Exception:
            return 0

    def get(self, key: str) -> Optional[str]:
        self._connect_if_needed()
        if self._redis:
            try:
                return self._redis.get(key)
            except Exception as e:
                logger.error(f"Redis get failed: {e}")
                self._redis = None
                if self._is_strict_env():
                    raise RuntimeError(f"Redis operation failed: {e}")
        self._ensure_fallback_allowed("get")
        return self._local_get(key)

    def ttl(self, key: str) -> int:
        self._connect_if_needed()
        if self._redis:
            try:
                return int(self._redis.ttl(key))
            except Exception as e:
                logger.error(f"Redis ttl failed: {e}")
                self._redis = None
                if self._is_strict_env():
                    raise RuntimeError(f"Redis operation failed: {e}")
        self._ensure_fallback_allowed("ttl")
        self._purge_if_expired(key)
        entry = self._local_store.get(key)
        if entry is None:
            return -2
        if entry[1] is None:
            return -1
        return max(0, int(entry[1] - time.monotonic()))

    def delete(self, key: str) -> bool:
        self._connect_if_needed()
        if self._redis:
            try:
                return bool(self._redis.delete(key))
            except Exception as e:
                logger.error(f"Redis delete failed: {e}")
                self._redis = None
                if self._is_strict_env():
                    raise RuntimeError(f"Redis operation failed: {e}")
        self._ensure_fallback_allowed("delete")
        return self._local_store.pop(key, None) is not None

    def incrby(self, key: str, amount: int, ttl_seconds: Optional[int] = None) -> int:
        """Atomically increments integer value by amount, setting TTL only when key is created."""
        self._connect_if_needed()
        if self._redis:
            try:
                pipe = self._redis.pipeline()
                pipe.incrby(key, amount)
                if ttl_seconds:
                    pipe.expire(key, ttl_seconds, nx=True)
                res = pipe.execute()
                return int(res[0])
            except Exception as e:
                logger.error(f"Redis incrby failed: {e}")
                self._redis = None
                if self._is_strict_env():
                    raise RuntimeError(f"Redis operation failed: {e}")
        self._ensure_fallback_allowed("incrby")
        with self._local_lock:
            existing_raw = self._local_get(key)
            existing_exp = self._local_store[key][1] if key in self._local_store else None
            val = int(existing_raw or 0) + amount
            if existing_exp is None and ttl_seconds:
                exp = time.monotonic() + ttl_seconds
            else:
                exp = existing_exp
            self._local_store[key] = (str(val), exp)
            return val

    def decrby(self, key: str, amount: int) -> int:
        self._connect_if_needed()
        if self._redis:
            try:
                val = self._redis.decrby(key, amount)
                return max(0, int(val))
            except Exception as e:
                logger.error(f"Redis decrby failed: {e}")
                self._redis = None
                if self._is_strict_env():
                    raise RuntimeError(f"Redis operation failed: {e}")
        self._ensure_fallback_allowed("decrby")
        existing_exp = self._local_store[key][1] if key in self._local_store else None
        val = max(0, int(self._local_get(key) or 0) - amount)
        self._local_store[key] = (str(val), existing_exp)
        return val

    def delete_pattern(self, pattern: str) -> int:
        """Deletes all keys matching a glob pattern using non-blocking SCAN."""
        self._connect_if_needed()
        if self._redis:
            try:
                deleted = 0
                for batch_key in self._redis.scan_iter(match=pattern, count=100):
                    deleted += int(self._redis.delete(batch_key))
                return deleted
            except Exception as e:
                logger.error(f"Redis delete_pattern failed: {e}")
                self._redis = None
                if self._is_strict_env():
                    raise RuntimeError(f"Redis operation failed: {e}")
        self._ensure_fallback_allowed("delete_pattern")
        regex = re.compile("^" + re.escape(pattern).replace(r"\*", ".*") + "$")
        to_del = [k for k in list(self._local_store.keys()) if regex.match(k)]
        for k in to_del:
            self._local_store.pop(k, None)
        return len(to_del)

    def check_rate_limit(self, key: str, max_requests: int = 10, window_seconds: int = 60) -> bool:
        """Atomic fixed-window rate limiter. Returns True if allowed, False if exceeded."""
        rate_key = f"rate_limit:{key}"
        self._connect_if_needed()
        if self._redis:
            try:
                current = int(self._redis.eval(_RATE_LIMIT_LUA, 1, rate_key, str(window_seconds)))
                return current <= max_requests
            except Exception as e:
                logger.error(f"Redis rate limit check failed: {e}")
                self._redis = None
                if self._is_strict_env():
                    raise RuntimeError(f"Redis operation failed: {e}")
        self._ensure_fallback_allowed("check_rate_limit")
        current = self.incrby(rate_key, 1, ttl_seconds=window_seconds)
        return current <= max_requests

    def eval_lua(self, script: str, keys: list, args: list) -> Any:
        """Atomically evaluates a Lua script in Redis with local fallback for dev/test only."""
        self._connect_if_needed()
        if self._redis:
            try:
                return self._redis.eval(script, len(keys), *keys, *args)
            except Exception as e:
                logger.error(f"Redis Lua script execution failed: {e}")
                self._redis = None
                if self._is_strict_env():
                    raise RuntimeError(f"Redis Lua evaluation failed: {e}")
        self._ensure_fallback_allowed("eval_lua")

        script_clean = script.strip()
        if "ERR_STUDENT_LIMIT" in script_clean:
            tokens = int(args[0])
            s_limit = int(args[1])
            sc_limit = int(args[2])
            p_limit = int(args[3])

            s_used = int(self._local_get(keys[0]) or 0)
            s_res = int(self._local_get(keys[3]) or 0)
            if s_used + s_res + tokens > s_limit:
                return ["ERR_STUDENT_LIMIT", str(s_used + s_res), str(s_limit)]

            if keys[1] not in ("NONE", ""):
                sc_used = int(self._local_get(keys[1]) or 0)
                sc_res = int(self._local_get(keys[4]) or 0)
                if sc_used + sc_res + tokens > sc_limit:
                    return ["ERR_SCHOOL_LIMIT", str(sc_used + sc_res), str(sc_limit)]

            p_used = int(self._local_get(keys[2]) or 0)
            p_res = int(self._local_get(keys[5]) or 0)
            if p_used + p_res + tokens > p_limit:
                return ["ERR_PLATFORM_LIMIT", str(p_used + p_res), str(p_limit)]

            self._local_set(keys[3], str(s_res + tokens))
            if keys[4] not in ("NONE", ""):
                sc_res = int(self._local_get(keys[4]) or 0)
                self._local_set(keys[4], str(sc_res + tokens))
            self._local_set(keys[5], str(p_res + tokens))
            self._local_set(keys[6], str(args[6]))
            return ["OK", str(tokens), str(s_used + s_res + tokens)]

        elif "RECONCILE" in script_clean or ("decrby" in script_clean and len(keys) >= 7):
            actual = int(args[0])
            reserved = int(args[2])

            self._local_set(keys[3], str(max(0, int(self._local_get(keys[3]) or 0) - reserved)))
            if keys[4] not in ("NONE", ""):
                self._local_set(keys[4], str(max(0, int(self._local_get(keys[4]) or 0) - reserved)))
            self._local_set(keys[5], str(max(0, int(self._local_get(keys[5]) or 0) - reserved)))
            self._local_store.pop(keys[6], None)

            s_used = int(self._local_get(keys[0]) or 0) + actual
            self._local_set(keys[0], str(s_used))
            if keys[1] not in ("NONE", ""):
                self._local_set(keys[1], str(int(self._local_get(keys[1]) or 0) + actual))
            self._local_set(keys[2], str(int(self._local_get(keys[2]) or 0) + actual))
            return ["OK", str(actual), str(s_used)]

        elif "REFUND" in script_clean or len(keys) == 4:
            reserved = int(args[0])
            self._local_set(keys[0], str(max(0, int(self._local_get(keys[0]) or 0) - reserved)))
            if keys[1] not in ("NONE", ""):
                self._local_set(keys[1], str(max(0, int(self._local_get(keys[1]) or 0) - reserved)))
            self._local_set(keys[2], str(max(0, int(self._local_get(keys[2]) or 0) - reserved)))
            self._local_store.pop(keys[3], None)
            return ["OK", str(reserved)]

        return ["OK"]

    def clear_all(self):
        """Used in test fixtures to wipe state cleanly."""
        if self._redis:
            try:
                self._redis.flushdb()
            except Exception:
                pass
        self._local_store.clear()


redis_client = RedisClient.get_client()
