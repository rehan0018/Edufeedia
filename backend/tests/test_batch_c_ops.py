"""Regression tests for Batch C (OPS-4 Redis hardening/auth health check, REL-5 Dockerfile HEALTHCHECK and /ready)."""

import json
import pathlib
from unittest.mock import patch

import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
os.environ["ENVIRONMENT"] = "test"

from app import main as app_main


def test_ops4_redis_hardening_and_authenticated_pong_healthcheck():
    compose = pathlib.Path("docker-compose.yml").read_text(encoding="utf-8")
    assert "container_name: edufeedia-api" not in compose
    assert "REDIS_PASSWORD must be set" in compose
    assert "--requirepass" in compose
    assert "--appendonly yes" in compose
    assert "--maxmemory 256mb" in compose
    assert "--maxmemory-policy noeviction" in compose
    assert "redis-cli -a" in compose
    assert "grep -q PONG" in compose

    ci = pathlib.Path(".github/workflows/ci.yml").read_text(encoding="utf-8")
    assert "REDIS_PASSWORD:" in ci

    env_ex = pathlib.Path(".env.example").read_text(encoding="utf-8")
    assert "REDIS_PASSWORD=" in env_ex


def test_rel5_dockerfile_has_healthcheck():
    df = pathlib.Path("Dockerfile").read_text(encoding="utf-8")
    assert "HEALTHCHECK " in df
    assert "/live" in df


def test_rel5_ready_fails_closed_when_redis_degraded():
    with patch.object(app_main.redis_client, "setex", return_value=True), \
         patch.object(app_main.redis_client, "get", return_value=None):
        resp = app_main.readiness_check()
    assert resp.status_code == 503
    body = json.loads(resp.body.decode("utf-8"))
    assert body["ready"] is False
    assert body["redis"] == "disconnected"
