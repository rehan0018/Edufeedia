import datetime
import hashlib
import hmac
import logging
import re
import secrets
import uuid
from typing import Any, Dict, List, Optional

import bcrypt
import jwt
from fastapi import Depends, Header, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session

from app.config import settings
from app.core.redis_client import redis_client
from app.database import get_db
from app.models.models import ChildProfile, User
from app.schemas.schemas import TokenData

logger = logging.getLogger("edufeedia.security")

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/login")

GOOGLE_JWKS_URL = "https://www.googleapis.com/oauth2/v3/certs"
_google_jwks_client: Optional[jwt.PyJWKClient] = None


def _get_google_jwks_client() -> jwt.PyJWKClient:
    global _google_jwks_client
    if _google_jwks_client is None:
        _google_jwks_client = jwt.PyJWKClient(GOOGLE_JWKS_URL)
    return _google_jwks_client


def normalize_email(email: str) -> str:
    """Single canonical email normalization helper."""
    return email.strip().lower() if email else ""


def _get_argon2_hasher():
    """Returns an Argon2id PasswordHasher if argon2-cffi is installed, else None."""
    try:
        from argon2 import PasswordHasher, Type
        return PasswordHasher(type=Type.ID, time_cost=2, memory_cost=65536, parallelism=2)
    except Exception:
        return None


_ARGON2_HASHER = _get_argon2_hasher()


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """
    Verifies passwords securely and strictly fails closed.
    Supports Argon2id ($argon2id$), bcrypt ($2b$/$2a$), and legacy PBKDF2 hashes.
    Any unrecognized format immediately returns False (no substring fallbacks).
    """
    if not plain_password or not hashed_password:
        return False
    try:
        # Argon2id verification (preferred modern KDF when argon2-cffi is installed)
        if hashed_password.startswith("$argon2id$"):
            if _ARGON2_HASHER is None:
                return False
            from argon2.exceptions import VerifyMismatchError, InvalidHashError
            try:
                return bool(_ARGON2_HASHER.verify(hashed_password, plain_password))
            except (VerifyMismatchError, InvalidHashError):
                return False

        pw_bytes = plain_password.encode("utf-8")
        # bcrypt 5 rejects > 72 byte inputs with ValueError
        if hashed_password.startswith("$2b$") or hashed_password.startswith("$2a$"):
            if len(pw_bytes) > 72:
                return False
            return bcrypt.checkpw(pw_bytes, hashed_password.encode("utf-8"))

        # Check legacy PBKDF2 format: pbkdf2_sha256$salt$hash
        if hashed_password.startswith("pbkdf2_sha256$"):
            parts = hashed_password.split("$", 2)
            if len(parts) == 3:
                salt, orig_hash = parts[1], parts[2]
                check = hashlib.pbkdf2_hmac("sha256", pw_bytes, salt.encode("utf-8"), 100000).hex()
                return hmac.compare_digest(check, orig_hash)

        return False
    except Exception:
        return False


def password_needs_rehash(hashed_password: str) -> bool:
    """Returns True when a verified login hash should be upgraded seamlessly."""
    if not hashed_password:
        return False
    if hashed_password.startswith("pbkdf2_sha256$"):
        return True
    if _ARGON2_HASHER is not None:
        if hashed_password.startswith("$argon2id$"):
            try:
                return bool(_ARGON2_HASHER.check_needs_rehash(hashed_password))
            except Exception:
                return False
        # Upgrade bcrypt hashes to Argon2id transparently when argon2-cffi is enabled
        return True
    return False


def get_password_hash(password: str) -> str:
    """
    Hashes passwords with Argon2id when argon2-cffi is installed;
    otherwise falls back to strong, salted bcrypt (work factor 12).
    """
    pw_bytes = password.encode("utf-8")
    if len(pw_bytes) > 72:
        raise ValueError("Password cannot exceed 72 bytes.")
    if _ARGON2_HASHER is not None:
        return _ARGON2_HASHER.hash(password)
    salt = bcrypt.gensalt(rounds=12)
    return bcrypt.hashpw(pw_bytes, salt).decode("utf-8")


def _encode_jwt(payload: dict, expire_at: datetime.datetime) -> str:
    now_utc = datetime.datetime.now(datetime.timezone.utc)
    claims = payload.copy()
    claims.update({
        "iss": settings.JWT_ISSUER,
        "aud": settings.JWT_AUDIENCE,
        "iat": int(now_utc.timestamp()),
        "exp": expire_at,
        "jti": str(uuid.uuid4()),
    })
    return jwt.encode(claims, settings.SECRET_KEY, algorithm=settings.ALGORITHM)


def _decode_jwt(token: str) -> dict:
    return jwt.decode(
        token,
        settings.SECRET_KEY,
        algorithms=[settings.ALGORITHM],
        audience=settings.JWT_AUDIENCE,
        issuer=settings.JWT_ISSUER,
        options={"require": ["exp", "sub", "iat"]},
    )


def create_access_token(
    data: dict,
    expires_delta: Optional[datetime.timedelta] = None,
    token_version: Optional[int] = None,
) -> str:
    now_utc = datetime.datetime.now(datetime.timezone.utc)
    expire = now_utc + (expires_delta or datetime.timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES))
    to_encode = data.copy()
    to_encode.setdefault("scope", "access")
    to_encode["token_version"] = token_version if token_version is not None else 1
    return _encode_jwt(to_encode, expire)


def create_refresh_token(user: User) -> str:
    """Creates a rotating refresh token bound to user's token_version."""
    now_utc = datetime.datetime.now(datetime.timezone.utc)
    expire = now_utc + datetime.timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS)
    payload = {
        "sub": normalize_email(user.email),
        "role": user.role,
        "scope": "refresh",
        "token_version": user.token_version or 1,
    }
    return _encode_jwt(payload, expire)


def create_kids_token(parent_user: User, child_id: str, expires_minutes: Optional[int] = None) -> str:
    """Issues a strictly scoped short-lived token limited to a single ChildProfile."""
    now_utc = datetime.datetime.now(datetime.timezone.utc)
    mins = expires_minutes or settings.KIDS_TOKEN_EXPIRE_MINUTES
    expire = now_utc + datetime.timedelta(minutes=mins)
    payload = {
        "sub": normalize_email(parent_user.email),
        "parent_user_id": parent_user.id,
        "role": "kids",
        "scope": "kids",
        "mode": "kids",
        "child_id": child_id,
        "token_version": parent_user.token_version or 1,
    }
    return _encode_jwt(payload, expire)


def create_parent_verified_token(parent_user: User, expires_minutes: int = 15) -> str:
    """Issues a short-lived step-up token proving recent server-side parent PIN verification."""
    now_utc = datetime.datetime.now(datetime.timezone.utc)
    expire = now_utc + datetime.timedelta(minutes=expires_minutes)
    payload = {
        "sub": normalize_email(parent_user.email),
        "parent_user_id": parent_user.id,
        "role": "parent",
        "scope": "parent_verified",
        "token_version": parent_user.token_version or 1,
    }
    return _encode_jwt(payload, expire)


def create_device_token(
    issuer_user: User,
    child_id: Optional[str] = None,
    student_user_id: Optional[str] = None,
    expires_days: int = 365,
) -> str:
    """Issues a scoped pairing token for the browser extension / companion app."""
    now_utc = datetime.datetime.now(datetime.timezone.utc)
    expire = now_utc + datetime.timedelta(days=expires_days)
    payload = {
        "sub": normalize_email(issuer_user.email),
        "issuer_user_id": issuer_user.id,
        "role": "device",
        "scope": "device",
        "child_id": child_id,
        "student_user_id": student_user_id,
        "token_version": issuer_user.token_version or 1,
    }
    return _encode_jwt(payload, expire)


def validate_password_complexity(password: str) -> None:
    """Enforces minimum 8 characters, maximum 72 UTF-8 bytes (bcrypt limit), and character variety."""
    if not password or len(password) < 8:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Password must be at least 8 characters long.",
        )
    if len(password.encode("utf-8")) > 72:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Password must not exceed 72 bytes.",
        )
    if not re.search(r"[a-zA-Z]", password) or not re.search(r"[0-9!@#$%^&*(),.?\":{}|<>_\-+=]", password):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Password must contain at least one letter and at least one number or special character.",
        )


def revoke_token(token: str, ttl_seconds: int = 3600) -> bool:
    """Revokes a JWT by storing its SHA-256 fingerprint in the Redis blacklist."""
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    return redis_client.setex(f"revoked_token:{token_hash}", ttl_seconds, "revoked")


def is_token_revoked(token: str) -> bool:
    """Checks if a JWT is present in the Redis revocation store."""
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    return bool(redis_client.get(f"revoked_token:{token_hash}"))


def _verify_token_version_and_pwd_timestamp(user: User, payload: dict) -> None:
    token_version = payload.get("token_version")
    current_version = user.token_version or 1
    if token_version is None or int(token_version) < current_version:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session has been revoked due to a password reset. Please log in with your new credentials.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if user.password_changed_at:
        token_iat = payload.get("iat")
        if token_iat:
            token_issued_at = datetime.datetime.fromtimestamp(token_iat, tz=datetime.timezone.utc)
            pwd_changed_at = user.password_changed_at
            if pwd_changed_at.tzinfo is None:
                pwd_changed_at = pwd_changed_at.replace(tzinfo=datetime.timezone.utc)
            pwd_changed_at = pwd_changed_at.replace(microsecond=0)
            if token_issued_at < pwd_changed_at:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Session has been revoked due to a password reset. Please log in with your new credentials.",
                    headers={"WWW-Authenticate": "Bearer"},
                )


def get_current_user(token: str = Depends(oauth2_scheme), db: Session = Depends(get_db)) -> User:
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )

    if is_token_revoked(token):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session has been terminated. Please log in again.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    try:
        payload = _decode_jwt(token)
        # Strictly reject non-access tokens (kids, device, refresh, parent_verified)
        scope = payload.get("scope", "access")
        mode = payload.get("mode")
        if scope != "access" or mode == "kids" or payload.get("role") in ("kids", "device"):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="This scoped token cannot access account endpoints.",
            )

        email: str = payload.get("sub")
        role: str = payload.get("role")
        if not email or not role:
            raise credentials_exception
        token_data = TokenData(email=normalize_email(email), role=role)
    except HTTPException:
        raise
    except jwt.PyJWTError:
        raise credentials_exception

    user = db.query(User).filter(User.email == token_data.email).first()
    if user is None:
        raise credentials_exception
    if user.account_status != "ACTIVE":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account is not active.",
        )

    _verify_token_version_and_pwd_timestamp(user, payload)
    return user


def get_kids_context(
    child_id: str,
    token: str = Depends(oauth2_scheme),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Authenticates and authorizes strictly scoped Kids Mode tokens bound to child_id."""
    if is_token_revoked(token):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Kids session has ended. Please ask a parent to re-open Kids Mode.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    try:
        payload = _decode_jwt(token)
    except jwt.PyJWTError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired Kids Mode token.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if payload.get("scope") != "kids" or payload.get("role") != "kids":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="A dedicated Kids Mode session token is required.",
        )

    token_child_id = payload.get("child_id")
    if not token_child_id or token_child_id != child_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: Kids token is not authorized for this child profile.",
        )

    parent_email = normalize_email(payload.get("sub", ""))
    parent = db.query(User).filter(User.email == parent_email).first()
    if not parent or parent.account_status != "ACTIVE":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Parent account unavailable.")

    _verify_token_version_and_pwd_timestamp(parent, payload)

    child = db.query(ChildProfile).filter(
        ChildProfile.id == child_id,
        ChildProfile.parent_user_id == parent.id,
    ).first()
    if not child:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Child profile not found.")

    return {"child": child, "parent": parent, "child_id": child.id}


def get_device_context(
    token: str = Depends(oauth2_scheme),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Authenticates strictly scoped device-protection pairing tokens."""
    if is_token_revoked(token):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Device pairing token has been revoked.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    try:
        payload = _decode_jwt(token)
    except jwt.PyJWTError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired device pairing token.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if payload.get("scope") != "device" or payload.get("role") != "device":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="A valid device pairing token is required.",
        )

    issuer_email = normalize_email(payload.get("sub", ""))
    issuer = db.query(User).filter(User.email == issuer_email).first()
    if not issuer or issuer.account_status != "ACTIVE":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Device owner account unavailable.")

    _verify_token_version_and_pwd_timestamp(issuer, payload)

    return {
        "issuer": issuer,
        "child_id": payload.get("child_id"),
        "student_user_id": payload.get("student_user_id"),
    }


def require_parent_pin_verified(
    current_user: User = Depends(get_current_user),
    x_parent_verified_token: Optional[str] = Header(default=None, alias="X-Parent-Verified-Token"),
) -> User:
    """Requires a valid, short-lived server-issued parent PIN step-up token."""
    if current_user.role != "parent":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Parent role required.")
    if not x_parent_verified_token:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Parent PIN verification required. Please verify your PIN to modify safety controls.",
        )
    if is_token_revoked(x_parent_verified_token):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Parent PIN verification expired. Please re-verify your PIN.",
        )
    try:
        payload = _decode_jwt(x_parent_verified_token)
    except jwt.PyJWTError:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid or expired Parent PIN verification token.",
        )
    if payload.get("scope") != "parent_verified" or payload.get("parent_user_id") != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Parent PIN verification token does not match this account.",
        )
    _verify_token_version_and_pwd_timestamp(current_user, payload)
    return current_user


class RoleChecker:
    def __init__(self, allowed_roles: List[str]):
        self.allowed_roles = allowed_roles

    def __call__(self, current_user: User = Depends(get_current_user)) -> User:
        if current_user.role not in self.allowed_roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You do not have permission to access this resource",
            )
        return current_user


def verify_google_id_token(id_token: str) -> Optional[dict]:
    """
    Verifies a Google ID token locally using Google's JWKS keys via PyJWT.
    Strictly requires GOOGLE_CLIENT_ID and checks aud, iss, exp, sub, and email_verified.
    """
    expected_client_id = settings.GOOGLE_CLIENT_ID
    if not expected_client_id:
        logger.error("Google ID token verification rejected: GOOGLE_CLIENT_ID is not configured.")
        return None
    if not id_token or len(id_token) > 4096:
        return None

    try:
        jwks_client = _get_google_jwks_client()
        signing_key = jwks_client.get_signing_key_from_jwt(id_token)
        token_info = jwt.decode(
            id_token,
            signing_key.key,
            algorithms=["RS256"],
            audience=expected_client_id,
            options={"require": ["exp", "iss", "sub", "aud"]},
        )

        if token_info.get("iss") not in ("accounts.google.com", "https://accounts.google.com"):
            return None
        if token_info.get("aud") != expected_client_id:
            return None
        if not token_info.get("sub"):
            return None
        if token_info.get("email_verified") is not True:
            return None

        return token_info
    except Exception as e:
        logger.warning(f"Error validating Google ID Token: {e}")
        return None
