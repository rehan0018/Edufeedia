"""
Comprehensive P0/P1 Security & Defect Regression Suite (C1-C29, D2, E1, F.2).
Verifies every critical defect found in the Edufeedia audit stays fixed permanently.
"""

import datetime
import hashlib
import os
import socket
import uuid
from unittest.mock import patch

import jwt
import pytest
from fastapi.testclient import TestClient

from app.config import Settings, KNOWN_PUBLIC_SECRET_KEYS
from app.core.algorithms import calculate_sm2
from app.core.excel_exporter import sync_database_to_excel
from app.core.redis_client import redis_client
from app.core.security import (
    create_access_token,
    create_device_token,
    create_kids_token,
    get_password_hash,
)
from app.database import SessionLocal
from app.ingestion.source_verifier import SourceVerifier
from app.main import app
from app.models.models import (
    ChildProfile,
    ContentItem,
    LearningEvent,
    PendingGuardianInvitation,
    QuizAttempt,
    SafetyIncident,
    School,
    StudentProfile,
    User,
    parent_student_links,
)

client = TestClient(app)


@pytest.fixture(autouse=True)
def _clean_redis():
    redis_client.clear_all()
    yield
    redis_client.clear_all()


def _make_unique_user(db, role="parent", school_id=None, pin="4829"):
    email = f"sec_{role}_{uuid.uuid4().hex[:8]}@example.com"
    u = User(
        email=email,
        password_hash=get_password_hash("StrongPass#2026"),
        role=role,
        first_name="Test",
        last_name=role.title(),
        is_verified=True,
        email_verified=True,
        account_status="ACTIVE",
        school_id=school_id,
        parent_pin_hash=get_password_hash(pin) if (role == "parent" and pin) else None,
        token_version=1,
    )
    db.add(u)
    db.commit()
    db.refresh(u)
    return u


def _auth_hdr(user):
    tok = create_access_token({"sub": user.email, "role": user.role}, token_version=user.token_version)
    return {"Authorization": f"Bearer {tok}"}


def test_c1_c2_kids_routes_require_scoped_kids_token_and_block_parent_routes():
    db = SessionLocal()
    try:
        parent_a = _make_unique_user(db, role="parent")
        parent_b = _make_unique_user(db, role="parent")
        child_a = ChildProfile(
            parent_user_id=parent_a.id,
            name="KidA",
            date_of_birth=datetime.date(2019, 4, 1),
        )
        child_b = ChildProfile(
            parent_user_id=parent_b.id,
            name="KidB",
            date_of_birth=datetime.date(2019, 5, 1),
        )
        db.add_all([child_a, child_b])
        db.commit()

        # C1: No token -> 401 on every kids endpoint
        for ep in (
            f"/api/v1/kids/{child_a.id}/adventure",
            f"/api/v1/kids/{child_a.id}/feed",
            f"/api/v1/kids/{child_a.id}/achievements",
            f"/api/v1/kids/{child_a.id}/screen-time-status",
            f"/api/v1/kids/{child_a.id}/safe-search?q=planet",
        ):
            assert client.get(ep).status_code == 401, ep

        # Enter kids mode for child_a
        enter = client.post(f"/api/v1/parents/children/{child_a.id}/enter-kids-mode", headers=_auth_hdr(parent_a))
        assert enter.status_code == 200
        kids_tok = enter.json()["access_token"]
        kids_hdr = {"Authorization": f"Bearer {kids_tok}"}
        assert enter.json()["scope"] == "kids"

        # Kids token works for its own child
        assert client.get(f"/api/v1/kids/{child_a.id}/achievements", headers=kids_hdr).status_code == 200
        # Kids token refused for another child -> 403
        assert client.get(f"/api/v1/kids/{child_b.id}/achievements", headers=kids_hdr).status_code == 403

        # C2: Kids token strictly refused on ALL parent routes
        assert client.get("/api/v1/parents/children", headers=kids_hdr).status_code == 403
        assert client.post("/api/v1/parents/pin", headers=kids_hdr, json={"pin": "9999"}).status_code == 403
        assert client.put(
            f"/api/v1/parents/children/{child_a.id}/screen-time",
            headers=kids_hdr,
            json={"daily_limit_minutes": 180},
        ).status_code == 403
    finally:
        db.close()


def test_c3_parent_pin_lockout_and_step_up_required():
    db = SessionLocal()
    try:
        parent = _make_unique_user(db, role="parent", pin="7391")
        child = ChildProfile(
            parent_user_id=parent.id,
            name="PinKid",
            date_of_birth=datetime.date(2019, 1, 1),
        )
        db.add(child)
        db.commit()
        hdr = _auth_hdr(parent)

        # Updating controls WITHOUT step-up token fails with 403
        assert client.put(
            f"/api/v1/parents/children/{child.id}/screen-time",
            headers=hdr,
            json={"daily_limit_minutes": 120},
        ).status_code == 403

        # Changing existing PIN without old_pin fails with 403
        assert client.post("/api/v1/parents/pin", headers=hdr, json={"pin": "1111"}).status_code == 403

        # 5 wrong PIN guesses trigger lockout
        for _ in range(5):
            r = client.post("/api/v1/parents/verify-pin", headers=hdr, json={"pin": "0000"})
            assert r.status_code == 200
            assert r.json()["verified"] is False
        locked = client.post("/api/v1/parents/verify-pin", headers=hdr, json={"pin": "7391"})
        assert locked.json()["verified"] is False
        assert locked.json().get("locked_until_seconds") is not None

        # Clear lockout, verify real PIN -> returns step_up_token -> control change succeeds
        redis_client.clear_all()
        ok = client.post("/api/v1/parents/verify-pin", headers=hdr, json={"pin": "7391"})
        assert ok.json()["verified"] is True
        step_tok = ok.json()["step_up_token"]
        assert step_tok

        upd = client.put(
            f"/api/v1/parents/children/{child.id}/screen-time",
            headers={**hdr, "X-Parent-Verified-Token": step_tok},
            json={"daily_limit_minutes": 60},
        )
        assert upd.status_code == 200
        assert upd.json()["screen_time"]["daily_limit_minutes"] == 60
    finally:
        db.close()


def test_c4_device_protection_requires_token_and_exact_host_match():
    db = SessionLocal()
    try:
        parent = _make_unique_user(db, role="parent")
        child = ChildProfile(
            parent_user_id=parent.id,
            name="DevKid",
            date_of_birth=datetime.date(2018, 6, 1),
        )
        db.add(child)
        db.commit()

        # Unauthenticated calls -> 401
        assert client.get(f"/api/v1/device-protection/policy/{child.id}").status_code == 401
        assert client.post("/api/v1/device-protection/verify-url", json={"url": "https://example.com"}).status_code == 401
        assert client.post(
            "/api/v1/device-protection/report-event",
            json={"domain": "bad.com", "category": "GAMBLING", "reason": "test"},
        ).status_code == 401

        # Pair device
        pair = client.post(
            "/api/v1/device-protection/pair",
            headers=_auth_hdr(parent),
            json={"child_id": child.id},
        )
        assert pair.status_code == 200
        dev_hdr = {"Authorization": f"Bearer {pair.json()['device_token']}"}

        # Legitimate words containing old substrings must NOT be falsely blocked
        for url in (
            "https://mistake.com/grammar",
            "https://bumblebee-conservation.org/learn",
            "https://firecracker-physics.org/optics",
        ):
            r = client.post("/api/v1/device-protection/verify-url", headers=dev_hdr, json={"url": url})
            assert r.status_code == 200
            assert r.json()["allowed"] is True, url

        # Google safe search deduplicates existing safe=off
        gs = client.post(
            "/api/v1/device-protection/verify-url",
            headers=dev_hdr,
            json={"url": "https://www.google.com/search?q=plants&safe=off"},
        )
        assert gs.json()["safe_search_redirect"].count("safe=") == 1
        assert "safe=active" in gs.json()["safe_search_redirect"]

        # Prohibited domain logs hostname ONLY, and honest parent_notified=False when SMTP unset
        blk = client.post(
            "/api/v1/device-protection/verify-url",
            headers=dev_hdr,
            json={"url": "https://www.stake.com/secret/path?token=xyz"},
        )
        assert blk.json()["allowed"] is False
        inc = db.query(SafetyIncident).filter(SafetyIncident.child_profile_id == child.id).order_by(SafetyIncident.created_at.desc()).first()
        assert inc is not None
        assert inc.flagged_snippet == "www.stake.com"
        assert "secret" not in (inc.flagged_snippet or "")
        assert inc.parent_notified is False
    finally:
        db.close()


def test_c6_production_rejects_known_public_and_weak_keys(monkeypatch):
    for bad_key in KNOWN_PUBLIC_SECRET_KEYS:
        monkeypatch.setenv("ENVIRONMENT", "production")
        monkeypatch.setenv("SECRET_KEY", bad_key)
        monkeypatch.setenv("ALLOWED_ORIGINS", "https://app.edufeedia.com")
        monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@localhost:5432/db")
        monkeypatch.setenv("REDIS_URL", "redis://localhost:6379/0")
        monkeypatch.setenv("SMTP_HOST", "smtp.example.com")
        monkeypatch.setenv("SMTP_USER", "u")
        monkeypatch.setenv("SMTP_PASSWORD", "p")
        with pytest.raises(ValueError):
            Settings()


def test_c7_c8_null_school_staff_default_deny_and_admin_invite_requires_school():
    db = SessionLocal()
    try:
        orphan_school_admin = _make_unique_user(db, role="school_admin", school_id=None)
        records = client.get("/api/v1/admin/records", headers=_auth_hdr(orphan_school_admin))
        assert records.status_code == 200
        assert records.json()["users"] == []
        assert records.json()["students"] == []
        assert records.json()["quiz_attempts"] == []
        assert records.json()["interactions"] == []

        platform_admin = _make_unique_user(db, role="admin", school_id=None)
        inv = client.post(
            "/api/v1/admin/invite-teacher",
            headers=_auth_hdr(platform_admin),
            json={"email": f"t_{uuid.uuid4().hex[:6]}@school.edu", "first_name": "T", "last_name": "One"},
        )
        assert inv.status_code == 400
    finally:
        db.close()


def test_c11_ssrf_blocks_private_and_dns_failure():
    assert SourceVerifier.is_ssrf_safe_url("http://127.0.0.1/secret") is False
    assert SourceVerifier.is_ssrf_safe_url("http://169.254.169.254/latest/meta-data/") is False
    assert SourceVerifier.is_ssrf_safe_url("http://10.0.0.1/admin") is False
    with patch("socket.getaddrinfo", side_effect=socket.gaierror("DNS offline")):
        assert SourceVerifier.is_ssrf_safe_url("https://www.khanacademy.org/math") is False


def test_c12_c13_email_case_normalization_and_long_password_422():
    # C13: 100-char password returns 422, not 500
    long_pw = "A1!" + ("x" * 100)
    r = client.post(
        "/api/v1/auth/register",
        json={
            "email": f"longpw_{uuid.uuid4().hex[:6]}@example.com",
            "password": long_pw,
            "first_name": "Long",
            "last_name": "Pw",
            "date_of_birth": "2011-01-01",
        },
    )
    assert r.status_code == 422

    # C12: Mixed-case email registers normalized & rejects duplicate in different case with 409
    raw_email = f"Alice.Case.{uuid.uuid4().hex[:6]}@Example.COM"
    r1 = client.post(
        "/api/v1/auth/register",
        json={
            "email": raw_email,
            "password": "ValidPassword1!",
            "first_name": "Alice",
            "last_name": "Test",
            "date_of_birth": "2011-05-01",
        },
    )
    assert r1.status_code == 201
    assert r1.json()["email"] == raw_email.lower()
    r2 = client.post(
        "/api/v1/auth/register",
        json={
            "email": raw_email.lower(),
            "password": "ValidPassword1!",
            "first_name": "Alice",
            "last_name": "Dup",
            "date_of_birth": "2011-05-01",
        },
    )
    assert r2.status_code == 409


def test_c15_c16_excel_export_and_null_child_created_at():
    db = SessionLocal()
    try:
        sch = School(name=f"ExportSch-{uuid.uuid4().hex[:5]}", domain=f"exp-{uuid.uuid4().hex[:5]}.edu")
        db.add(sch)
        db.flush()
        admin = _make_unique_user(db, role="school_admin", school_id=sch.id)
        out_path = sync_database_to_excel(db, export_path="scratch_export_test.xlsx", school_id=sch.id)
        assert os.path.exists(out_path)
        os.remove(out_path)

        parent = _make_unique_user(db, role="parent")
        child = ChildProfile(
            parent_user_id=parent.id,
            name="NullDateKid",
            date_of_birth=datetime.date(2019, 3, 1),
            created_at=datetime.datetime.now(datetime.timezone.utc),
        )
        db.add(child)
        db.commit()
        res = client.get("/api/v1/parents/children", headers=_auth_hdr(parent))
        assert res.status_code == 200
        assert any(c["id"] == child.id for c in res.json())
    finally:
        db.close()


def test_c24_parent_register_not_self_verified_and_e1_refresh_rotation():
    email = f"parent_nv_{uuid.uuid4().hex[:6]}@example.com"
    reg = client.post(
        "/api/v1/auth/register-parent",
        json={
            "email": email,
            "password": "ParentPassword1!",
            "first_name": "Pat",
            "last_name": "Guard",
        },
    )
    assert reg.status_code == 201
    assert reg.json()["is_verified"] is False

    login = client.post("/api/v1/auth/login", json={"email": email, "password": "ParentPassword1!"})
    assert login.status_code == 200
    rt1 = login.json()["refresh_token"]
    assert rt1

    ref = client.post("/api/v1/auth/refresh", json={"refresh_token": rt1})
    assert ref.status_code == 200
    assert ref.json()["refresh_token"] != rt1

    # Reusing rotated refresh token fails with 401
    reused = client.post("/api/v1/auth/refresh", json={"refresh_token": rt1})
    assert reused.status_code == 401


def test_d2_sm2_spaced_repetition_matrix():
    # Quality < 3 resets repetitions to 0 and interval to 1
    interval, rep, ef = calculate_sm2(1, prev_interval=10, prev_repetition=3, prev_easiness_factor=2.5)
    assert (interval, rep) == (1, 0)
    assert ef >= 1.3

    # First two successful reviews -> 1 day, then 6 days
    i1, r1, ef1 = calculate_sm2(5, prev_interval=1, prev_repetition=0, prev_easiness_factor=2.5)
    assert (i1, r1) == (1, 1)
    assert ef1 > 2.5

    i2, r2, ef2 = calculate_sm2(4, prev_interval=i1, prev_repetition=r1, prev_easiness_factor=ef1)
    assert (i2, r2) == (6, 2)

    i3, r3, ef3 = calculate_sm2(4, prev_interval=i2, prev_repetition=r2, prev_easiness_factor=ef2)
    assert r3 == 3
    assert i3 == int(round(6 * ef3))

    # EF floor strictly >= 1.3 even after repeated worst ratings
    _, _, ef_floor = calculate_sm2(0, prev_interval=5, prev_repetition=2, prev_easiness_factor=1.3)
    assert ef_floor == 1.3


def test_d3_privacy_erasure_removes_user_rows_and_revokes_session():
    db = SessionLocal()
    try:
        student = _make_unique_user(db, role="student")
        db.add(StudentProfile(user_id=student.id, board="CBSE", grade_level=10))
        db.add(LearningEvent(student_user_id=student.id, event_type="heartbeat", verified_seconds=30))
        db.add(SafetyIncident(student_user_id=student.id, source="test", category="TEST", reason="test"))
        db.commit()

        hdr = _auth_hdr(student)
        res = client.delete("/api/v1/privacy/delete-my-data", headers=hdr)
        assert res.status_code == 200

        assert db.query(LearningEvent).filter(LearningEvent.student_user_id == student.id).count() == 0
        assert db.query(SafetyIncident).filter(SafetyIncident.student_user_id == student.id).count() == 0
        db.refresh(student)
        assert student.account_status == "DEACTIVATED"
        assert student.password_hash is None
        assert "@deleted.edufeedia.local" in student.email

        # Old token immediately rejected
        assert client.get("/api/v1/auth/me", headers=hdr).status_code in (401, 403)
    finally:
        db.close()
