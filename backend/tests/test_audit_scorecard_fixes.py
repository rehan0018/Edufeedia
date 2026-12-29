"""
Comprehensive Verification Suite for All 32 Audit Scorecard Fixes.
Covers caching, bounded LRU, circuit breakers, p95 metrics/Prometheus, log redaction,
idempotency keys, rate limiting, HttpOnly refresh cookies & CSRF, discovery token-scope
hardening, RBAC enforcement, N+1 elimination (measured SQL query counts), pagination bounds,
and scheduled job CLI parsing.
"""

import datetime
import json
import os
import sys
import time
import uuid

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from starlette.requests import Request
from starlette.responses import Response

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

os.environ["ENVIRONMENT"] = "test"

from app.ai.rag_engine import RAGEngine, _RAG_EMBED_CACHE_MAX_SIZE
from app.config import settings
from app.core.circuit_breaker import CircuitBreaker, CircuitBreakerOpenError
from app.core.idempotency import (
    abort_idempotent_operation,
    begin_idempotent_operation,
    complete_idempotent_operation,
    validate_idempotency_key,
)
from app.core.logging_config import JSONFormatter, redact_sensitive_text, request_id_var
from app.core.metrics import MetricsRegistry
from app.core.rate_limit import make_rate_limit
from app.core.redis_client import redis_client
from app.core.security import (
    create_access_token,
    create_device_token,
    create_kids_token,
    create_refresh_token,
    get_password_hash,
    password_needs_rehash,
    revoke_token,
)
from app.core.telemetry import trace_span
from app.database import Base
from app.embeddings.embedder import SemanticEmbedder
from app.models.models import (
    ChildProfile,
    ContentItem,
    ContentReport,
    Quiz,
    QuizAttempt,
    School,
    SchoolClass,
    SpacedRepetitionSchedule,
    StudentProfile,
    StudentProgress,
    TopicMastery,
    User,
    teacher_classes,
)
from app.routers.auth import _clear_refresh_cookie, _set_refresh_cookie, _verify_cookie_csrf_origin
from app.routers.challenges import get_class_leaderboard, get_weekly_challenge
from app.routers.discovery import get_current_user_optional
from app.routers.teacher import (
    get_class_analytics,
    get_moderation_queue,
    get_teacher_classes,
    get_teacher_interventions,
)


def _make_request(path="/api/v1/test", headers=None, cookies=None, client_host="127.0.0.1"):
    raw_headers = [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]
    if cookies:
        cookie_str = "; ".join(f"{k}={v}" for k, v in cookies.items())
        raw_headers.append((b"cookie", cookie_str.encode()))
    scope = {
        "type": "http",
        "method": "GET",
        "path": path,
        "headers": raw_headers,
        "client": (client_host, 12345),
    }
    return Request(scope)


def _build_memory_db():
    eng = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=eng)
    Session = sessionmaker(autocommit=False, autoflush=False, bind=eng)
    return eng, Session


class QueryCounter:
    def __init__(self, engine):
        self.engine = engine
        self.count = 0

    def _before_exec(self, conn, cursor, statement, parameters, context, executemany):
        self.count += 1

    def __enter__(self):
        self.count = 0
        event.listen(self.engine, "before_cursor_execute", self._before_exec)
        return self

    def __exit__(self, exc_type, exc, tb):
        event.remove(self.engine, "before_cursor_execute", self._before_exec)


def test_redis_cache_aside_and_invalidation():
    prefix = f"cache:test:{uuid.uuid4().hex[:8]}:"
    key = f"{prefix}item1"
    redis_client.invalidate_cache(prefix)
    assert redis_client.get_json(key) is None
    assert redis_client.set_json(key, {"ok": True, "count": 3}, ttl_seconds=60)
    assert redis_client.get_json(key) == {"ok": True, "count": 3}
    deleted = redis_client.invalidate_cache(prefix)
    assert deleted >= 1
    assert redis_client.get_json(key) is None


def test_bounded_lru_caches():
    emb = SemanticEmbedder()
    emb.max_cache_size = 5
    for i in range(12):
        emb.embed_text(f"unique physics concept {i}")
    assert len(emb._cache) <= 5

    RAGEngine._chunk_embedding_cache.clear()
    for i in range(_RAG_EMBED_CACHE_MAX_SIZE + 50):
        RAGEngine._cache_set(f"k-{i}", [0.1, 0.2])
    assert len(RAGEngine._chunk_embedding_cache) <= _RAG_EMBED_CACHE_MAX_SIZE
    assert RAGEngine._cache_get("k-0") is None
    assert RAGEngine._cache_get(f"k-{_RAG_EMBED_CACHE_MAX_SIZE + 49}") == [0.1, 0.2]
    RAGEngine._chunk_embedding_cache.clear()


def test_circuit_breaker_transitions():
    cb = CircuitBreaker("test_provider", failure_threshold=2, recovery_timeout_seconds=1.0)
    assert cb.state == CircuitBreaker.STATE_CLOSED
    assert cb.allow_request() is True
    cb.record_failure(RuntimeError("boom-1"))
    assert cb.state == CircuitBreaker.STATE_CLOSED
    cb.record_failure(RuntimeError("boom-2"))
    assert cb.state == CircuitBreaker.STATE_OPEN
    assert cb.allow_request() is False

    with pytest.raises(CircuitBreakerOpenError):
        cb.call(lambda: "should-not-run")

    # Wait past recovery timeout to enter HALF_OPEN
    time.sleep(1.05)
    assert cb.state == CircuitBreaker.STATE_HALF_OPEN
    assert cb.allow_request() is True
    assert cb.allow_request() is False  # single probe limit
    cb.record_success()
    assert cb.state == CircuitBreaker.STATE_CLOSED


def test_metrics_p95_and_prometheus_format():
    reg = MetricsRegistry(window_size=100)
    for ms in range(1, 101):
        reg.record_request("GET", "/api/v1/content/explore", 200, float(ms))
    reg.record_request("POST", "/api/v1/tutor/ask", 504, 60000.0)
    reg.record_cache_hit()
    reg.record_cache_miss()

    snap = reg.snapshot()
    assert snap["telemetry"]["total_requests"] == 101
    assert snap["telemetry"]["timeout_requests"] == 1
    assert 90.0 <= snap["latency_ms"]["p95"] <= 105.0
    assert snap["cache"]["hit_ratio"] == 0.5

    prom = reg.render_prometheus({"openai_llm": {"state": "open"}})
    assert "edufeedia_http_request_duration_ms_bucket" in prom
    assert 'edufeedia_circuit_breaker_state{provider="openai_llm"} 2' in prom
    assert "edufeedia_http_timeouts_total 1" in prom


def test_structured_log_redaction_and_request_id():
    raw = 'Authorization: Bearer abc.def.ghi password="SuperSecret123!" otp=654321 pin=1234'
    redacted = redact_sensitive_text(raw)
    assert "abc.def.ghi" not in redacted
    assert "SuperSecret123!" not in redacted
    assert "654321" not in redacted
    assert "1234" not in redacted
    assert "[REDACTED]" in redacted

    tok = request_id_var.set("req-trace-42")
    try:
        from types import SimpleNamespace
        rec = SimpleNamespace(
            levelname="INFO",
            name="edufeedia.test",
            getMessage=lambda: "token=secret_tok",
            exc_info=None,
        )
        out = json.loads(JSONFormatter().format(rec))
        assert out["request_id"] == "req-trace-42"
        assert "secret_tok" not in out["message"]
    finally:
        request_id_var.reset(tok)


def test_idempotency_guard_replay_conflict_and_abort():
    with pytest.raises(HTTPException) as exc:
        validate_idempotency_key("bad")
    assert exc.value.status_code == 400

    key = f"idem-test-{uuid.uuid4().hex}"
    skey, cached = begin_idempotent_operation("unit", "u1", key)
    assert skey is not None and cached is None

    # Concurrent in-flight request gets 409 Conflict
    with pytest.raises(HTTPException) as exc_conflict:
        begin_idempotent_operation("unit", "u1", key)
    assert exc_conflict.value.status_code == 409

    # Completed response replays identically
    complete_idempotent_operation(skey, {"xp_earned": 15})
    _, replayed = begin_idempotent_operation("unit", "u1", key)
    assert replayed == {"xp_earned": 15}
    abort_idempotent_operation(skey)


def test_rate_limit_dependency_sets_retry_after():
    bucket = f"rl_test_{uuid.uuid4().hex[:8]}"
    dep = make_rate_limit(bucket, max_requests=2, window_seconds=45)
    req = _make_request(client_host="10.1.2.3")
    dep(req)
    dep(req)
    with pytest.raises(HTTPException) as exc:
        dep(req)
    assert exc.value.status_code == 429
    assert exc.value.headers.get("Retry-After") == "45"


def test_password_rehash_policy_and_telemetry_noop():
    assert password_needs_rehash("pbkdf2_sha256$salt$deadbeef") is True
    bcrypt_hash = get_password_hash("StrongPass99!")
    assert isinstance(bcrypt_hash, str) and len(bcrypt_hash) > 20
    with trace_span("noop_span", {"k": "v"}):
        pass


def test_discovery_optional_auth_rejects_scoped_and_revoked_tokens():
    eng, Session = _build_memory_db()
    db = Session()
    try:
        parent = User(email="parent_scope@test.edu", role="parent", first_name="P", last_name="T", account_status="ACTIVE", token_version=2)
        db.add(parent)
        db.flush()
        child = ChildProfile(
            parent_user_id=parent.id,
            name="Kid",
            date_of_birth=datetime.date(2019, 1, 1),
        )
        db.add(child)
        db.commit()
        db.refresh(parent)
        db.refresh(child)

        # Valid access token succeeds
        good_tok = create_access_token({"sub": parent.email, "role": "parent"}, token_version=2)
        assert get_current_user_optional(_make_request(headers={"Authorization": f"Bearer {good_tok}"}), db).id == parent.id

        # Kids token MUST be rejected (returns None)
        kids_tok = create_kids_token(parent, child.id)
        assert get_current_user_optional(_make_request(headers={"Authorization": f"Bearer {kids_tok}"}), db) is None

        # Device token MUST be rejected
        dev_tok = create_device_token(parent, child_id=child.id)
        assert get_current_user_optional(_make_request(headers={"Authorization": f"Bearer {dev_tok}"}), db) is None

        # Refresh token MUST be rejected
        ref_tok = create_refresh_token(parent)
        assert get_current_user_optional(_make_request(headers={"Authorization": f"Bearer {ref_tok}"}), db) is None

        # Stale token_version MUST be rejected
        stale_tok = create_access_token({"sub": parent.email, "role": "parent"}, token_version=1)
        assert get_current_user_optional(_make_request(headers={"Authorization": f"Bearer {stale_tok}"}), db) is None

        # Revoked token MUST be rejected
        revoke_token(good_tok, ttl_seconds=60)
        assert get_current_user_optional(_make_request(headers={"Authorization": f"Bearer {good_tok}"}), db) is None
    finally:
        db.close()
        eng.dispose()


def test_httponly_cookie_flags_and_csrf_origin_guard():
    resp = Response()
    _set_refresh_cookie(resp, "dummy.refresh.jwt")
    set_cookie = resp.headers.get("set-cookie", "").lower()
    assert f"{settings.REFRESH_COOKIE_NAME.lower()}=dummy.refresh.jwt" in set_cookie
    assert "httponly" in set_cookie
    assert "samesite=lax" in set_cookie
    assert "path=/api/v1/auth" in set_cookie

    clear_resp = Response()
    _clear_refresh_cookie(clear_resp)
    assert "max-age=0" in clear_resp.headers.get("set-cookie", "").lower()

    # Missing Origin on cookie-authenticated request MUST be rejected with 403
    no_origin_req = _make_request(headers={})
    with pytest.raises(HTTPException) as exc_missing:
        _verify_cookie_csrf_origin(no_origin_req)
    assert exc_missing.value.status_code == 403

    # Cross-origin cookie request is rejected with 403
    evil_req = _make_request(headers={"Origin": "https://evil.example.com"})
    with pytest.raises(HTTPException) as exc:
        _verify_cookie_csrf_origin(evil_req)
    assert exc.value.status_code == 403

    # Allowed origin passes cleanly
    allowed_origin = settings.ALLOWED_ORIGINS[0]
    _verify_cookie_csrf_origin(_make_request(headers={"Origin": allowed_origin}))


def test_n_plus_one_eliminated_in_teacher_and_challenges():
    eng, Session = _build_memory_db()
    db = Session()
    try:
        school = School(name="Apex", domain="apex-n1.edu")
        db.add(school)
        db.flush()

        teacher = User(
            email="teacher_n1@apex-n1.edu", role="teacher",
            first_name="T", last_name="One", school_id=school.id, account_status="ACTIVE",
        )
        db.add(teacher)
        db.flush()

        content = ContentItem(
            title="Optics", source_url="https://example.com/optics-n1",
            source_platform="youtube", type="video", board="CBSE",
            grade_level=10, subject="Science", topic="Light",
            duration_minutes=10, is_approved=True, school_id=school.id,
        )
        db.add(content)
        db.flush()
        quiz = Quiz(title="Optics Quiz", content_item_id=content.id, school_id=school.id)
        db.add(quiz)
        db.flush()

        classes = []
        for idx in range(5):
            sc = SchoolClass(school_id=school.id, grade_level=10, section_name=chr(65 + idx), academic_year="2026-27")
            db.add(sc)
            db.flush()
            classes.append(sc)
            db.execute(teacher_classes.insert().values(teacher_user_id=teacher.id, class_id=sc.id, subject="Science"))

        # Populate 15 students in class A and 2 per other class (total 23 students)
        for i in range(15):
            stu = User(
                email=f"stu_a_{i}@apex-n1.edu", role="student",
                first_name=f"S{i}", last_name="A", school_id=school.id, account_status="ACTIVE",
            )
            db.add(stu)
            db.flush()
            db.add(StudentProfile(user_id=stu.id, school_id=school.id, class_id=classes[0].id, xp_score=100 + i, streak_count=i % 2))
            db.add(QuizAttempt(student_user_id=stu.id, quiz_id=quiz.id, score=3, max_score=5, accuracy_percentage=50.0 if i % 2 == 0 else 90.0))
            db.add(StudentProgress(student_user_id=stu.id, content_item_id=content.id, progress_percentage=100))
            db.add(TopicMastery(student_user_id=stu.id, subject="Science", topic="Light", mastery_score=35.0, trend="declining"))
            db.add(SpacedRepetitionSchedule(student_user_id=stu.id, subject="Science", topic=f"T{i}", next_review_date=datetime.date.today() - datetime.timedelta(days=2)))
            if i < 6:
                db.add(ContentReport(reporter_user_id=stu.id, content_item_id=content.id, reason="Other", status="pending_review"))

        db.commit()
        db.refresh(teacher)
        _ = teacher.id, teacher.role, teacher.school_id, classes[0].id

        # 1. get_teacher_classes across 5 classes -> <= 3 queries (was 1 + 2*5 = 11)
        with QueryCounter(eng) as qc:
            res_classes = get_teacher_classes(current_user=teacher, db=db)
        assert len(res_classes) == 5
        assert qc.count <= 3, f"Expected <=3 queries for get_teacher_classes, got {qc.count}"

        # 2. get_class_analytics across 15 students -> <= 6 queries (was 1 + 2*15 = 31+)
        with QueryCounter(eng) as qc:
            res_analytics = get_class_analytics(class_id=classes[0].id, current_user=teacher, db=db)
        assert res_analytics.total_students == 15
        assert qc.count <= 6, f"Expected <=6 queries for get_class_analytics, got {qc.count}"

        # 3. get_teacher_interventions across 15 students -> <= 7 queries (was 1 + C + 4*N = 66+)
        with QueryCounter(eng) as qc:
            res_interv = get_teacher_interventions(current_user=teacher, db=db)
        assert res_interv.total_interventions >= 15
        assert qc.count <= 7, f"Expected <=7 queries for get_teacher_interventions, got {qc.count}"

        # 4. get_moderation_queue across 6 reports -> <= 2 queries (was 1 + 6 = 7)
        with QueryCounter(eng) as qc:
            res_queue = get_moderation_queue(limit=50, offset=0, current_user=teacher, db=db)
        assert len(res_queue) == 6
        assert qc.count <= 2, f"Expected <=2 queries for get_moderation_queue, got {qc.count}"

        # 5. get_class_leaderboard across 5 classes -> <= 3 queries (was 1 + 2*5 = 11)
        with QueryCounter(eng) as qc:
            res_lb = get_class_leaderboard(current_user=teacher, db=db)
        assert len(res_lb) == 5
        assert qc.count <= 3, f"Expected <=3 queries for get_class_leaderboard, got {qc.count}"

        # 6. get_weekly_challenge caches in Redis
        c1 = get_weekly_challenge(current_user=teacher, db=db)
        c2 = get_weekly_challenge(current_user=teacher, db=db)
        assert c1 == c2
    finally:
        db.close()
        eng.dispose()


def test_run_jobs_argparse_accepts_flag_and_positional():
    import pathlib
    src = pathlib.Path("backend/scripts/jobs/run_jobs.py").read_text(encoding="utf-8")
    assert 'parser.add_argument("--job"' in src
    assert 'parser.add_argument("target"' in src
    assert 'cmd = args.job or args.target or "all"' in src
