"""Regression test for SEC-3 / HP20: atomic Redis OTP rate-limit and attempt counters."""

from concurrent.futures import ThreadPoolExecutor
import os
import sys
import uuid

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
os.environ["ENVIRONMENT"] = "test"

from app.core.redis_client import redis_client


def test_atomic_incrby_under_parallel_otp_burst():
    key = f"otp_race_test:{uuid.uuid4().hex}"
    redis_client.delete(key)

    def _hit(_):
        return redis_client.incrby(key, 1, ttl_seconds=600)

    with ThreadPoolExecutor(max_workers=10) as ex:
        counts = sorted(ex.map(_hit, range(20)))

    assert counts == list(range(1, 21))
    assert int(redis_client.get(key)) == 20
    assert redis_client.ttl(key) > 0
    redis_client.delete(key)


def test_privacy_router_uses_atomic_incrby_for_otp():
    import pathlib
    src = pathlib.Path("backend/app/routers/privacy.py").read_text(encoding="utf-8")
    assert "redis_client.incrby(rate_key, 1, ttl_seconds=900)" in src
    assert "redis_client.incrby(attempts_key, 1, ttl_seconds=600)" in src
    assert "redis_client.setex(rate_key," not in src
    assert "redis_client.setex(attempts_key," not in src
