"""
Security Regression Test Suite: Password Hashing and Fail-Closed Verification.
Ensures zero authentication bypass regressions across bcrypt ($2b$, $2a$),
legacy PBKDF2, unknown formats, and historical substring/plaintext vulnerabilities.
"""

import os
import sys
import hashlib
import bcrypt
import pytest

sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.core.security import verify_password, get_password_hash
from app.database import SessionLocal
from app.models.models import User
from scripts.create_admin import create_admin


def test_bcrypt_roundtrip_verification():
    """Bcrypt hashed passwords created via get_password_hash verify correctly."""
    plain = "P@ssw0rdSecure2026!"
    hashed = get_password_hash(plain)

    assert hashed.startswith("$2b$")
    assert verify_password(plain, hashed) is True
    assert verify_password("WrongPassword123!", hashed) is False


def test_standard_bcrypt_2a_and_2b_compatibility():
    """Standard $2a$ and $2b$ hashes created with standard bcrypt library verify properly."""
    plain = "BcryptDirectPassword#2026"
    
    # 2b salt
    salt_2b = bcrypt.gensalt(prefix=b"2b", rounds=10)
    hash_2b = bcrypt.hashpw(plain.encode("utf-8"), salt_2b).decode("utf-8")
    assert verify_password(plain, hash_2b) is True
    assert verify_password("WrongBcryptPass", hash_2b) is False

    # 2a salt
    salt_2a = bcrypt.gensalt(prefix=b"2a", rounds=10)
    hash_2a = bcrypt.hashpw(plain.encode("utf-8"), salt_2a).decode("utf-8")
    assert verify_password(plain, hash_2a) is True
    assert verify_password("WrongBcryptPass", hash_2a) is False


def test_pbkdf2_legacy_format_roundtrip():
    """Legacy PBKDF2 hashes (pbkdf2_sha256$salt$hex) verify correctly and reject invalid credentials."""
    plain = "LegacyPBKDF2SecretKey!"
    salt = "randomsalt123"
    derived = hashlib.pbkdf2_hmac("sha256", plain.encode("utf-8"), salt.encode("utf-8"), 100000).hex()
    pbkdf2_hash = f"pbkdf2_sha256${salt}${derived}"

    assert verify_password(plain, pbkdf2_hash) is True
    assert verify_password("WrongLegacyPassword", pbkdf2_hash) is False
    # Malformed PBKDF2 structure
    assert verify_password(plain, "pbkdf2_sha256$malformed") is False


def test_fail_closed_on_unknown_and_malformed_formats():
    """Unrecognized or unsupported hash formats immediately fail closed."""
    plain = "TestPassword123!"

    # MD5 / SHA-1 / SHA-256 raw strings
    assert verify_password(plain, hashlib.md5(plain.encode()).hexdigest()) is False
    assert verify_password(plain, hashlib.sha256(plain.encode()).hexdigest()) is False
    assert verify_password(plain, f"argon2id$v=19$m=65536,t=3,p=4${plain}") is False
    assert verify_password(plain, "random_garbage_string_not_a_hash") is False
    assert verify_password(plain, "") is False
    assert verify_password("", "$2b$12$somehash") is False


def test_regression_no_plaintext_equal_bypass():
    """CRITICAL REGRESSION: Plaintext comparison must NEVER verify (historical bypass bug)."""
    password = "secret_plaintext_password"
    # Even if stored password_hash is literally equal to plaintext, verify_password must return False
    assert verify_password(password, password) is False


def test_regression_no_substring_match_bypass():
    """CRITICAL REGRESSION: Substring match must NEVER verify (historical bypass bug)."""
    stored_hash = "$2b$12$abcdpasswordxyz1234567890abcdefghijklmnopqrstuv"
    
    # Substrings present in the stored hash
    assert verify_password("password", stored_hash) is False
    assert verify_password("abcd", stored_hash) is False
    assert verify_password("2b", stored_hash) is False
    assert verify_password("$2b$", stored_hash) is False
    assert verify_password("xyz", stored_hash) is False


def test_create_admin_script_hash_verification():
    """Accounts created via create_admin.py produce hashes that verify cleanly with verify_password."""
    db = SessionLocal()
    admin_email = "test_bootstrap_admin@edufeedia.internal"
    admin_pass = "BootstrapAdminStrongPass#2026"

    try:
        # Cleanup if exists
        existing = db.query(User).filter(User.email == admin_email).first()
        if existing:
            db.delete(existing)
            db.commit()

        success = create_admin(
            email=admin_email,
            password=admin_pass,
            first_name="AdminTest",
            last_name="Bootstrap",
            role="admin"
        )
        assert success is True

        user = db.query(User).filter(User.email == admin_email).first()
        assert user is not None
        assert user.password_hash.startswith("$2b$")
        assert verify_password(admin_pass, user.password_hash) is True
        assert verify_password("IncorrectAdminPassword!", user.password_hash) is False
    finally:
        # Clean up created test admin
        user = db.query(User).filter(User.email == admin_email).first()
        if user:
            db.delete(user)
            db.commit()
        db.close()
