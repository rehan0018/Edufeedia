import datetime
import hashlib
import secrets
from typing import Any, Dict, Optional

import jwt
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, EmailStr, Field, field_validator
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import settings
from app.core.age_policy import StudentAgePolicy
from app.core.email_service import email_service
from app.core.redis_client import redis_client
from app.core.security import (
    _decode_jwt,
    create_access_token,
    create_refresh_token,
    get_current_user,
    get_password_hash,
    is_token_revoked,
    normalize_email,
    oauth2_scheme,
    password_needs_rehash,
    revoke_token,
    validate_password_complexity,
    verify_google_id_token,
    verify_password,
)
from app.database import get_db
from app.models.models import (
    PendingGuardianInvitation,
    StaffInvitation,
    StudentProfile,
    User,
    parent_student_links,
)
from app.schemas.schemas import ParentRegister, Token, UserLogin, UserOut, UserRegister

router = APIRouter(prefix="/auth", tags=["auth"])


def _hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _set_refresh_cookie(response: Response, refresh_token: str) -> None:
    """Stores rotating refresh token in an HttpOnly, SameSite=Lax (Secure in prod) cookie."""
    response.set_cookie(
        key=settings.REFRESH_COOKIE_NAME,
        value=refresh_token,
        max_age=settings.REFRESH_TOKEN_EXPIRE_DAYS * 86400,
        httponly=True,
        secure=settings.COOKIE_SECURE,
        samesite=settings.COOKIE_SAMESITE,
        path="/api/v1/auth",
    )


def _clear_refresh_cookie(response: Response) -> None:
    response.delete_cookie(
        key=settings.REFRESH_COOKIE_NAME,
        httponly=True,
        secure=settings.COOKIE_SECURE,
        samesite=settings.COOKIE_SAMESITE,
        path="/api/v1/auth",
    )


def _verify_cookie_csrf_origin(request: Request) -> None:
    """
    Defends cookie-authenticated refresh calls against cross-origin CSRF.
    Strictly rejects BOTH missing and mismatched Origin headers (fail closed).
    Note: SameSite=Lax protects only while SPA and API share a single site (e.g. one nginx origin).
    """
    origin = (request.headers.get("Origin") or "").strip()
    if not origin or origin not in settings.ALLOWED_ORIGINS:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Missing or disallowed Origin header on cookie-authenticated request.",
        )


class InviteActivationRequest(BaseModel):
    token: str = Field(..., min_length=8, max_length=256)
    password: str = Field(..., min_length=8, max_length=72)
    first_name: Optional[str] = None
    last_name: Optional[str] = None

    @field_validator("password")
    @classmethod
    def _pw_bytes(cls, v: str) -> str:
        if len(v.encode("utf-8")) > 72:
            raise ValueError("Password must not exceed 72 bytes.")
        return v


class ForgotPasswordRequest(BaseModel):
    email: EmailStr

    @field_validator("email", mode="before")
    @classmethod
    def _norm(cls, v):
        return normalize_email(v) if isinstance(v, str) else v


class ResetPasswordRequest(BaseModel):
    token: str = Field(..., min_length=8, max_length=256)
    new_password: str = Field(..., min_length=8, max_length=72)

    @field_validator("new_password")
    @classmethod
    def _pw_bytes(cls, v: str) -> str:
        if len(v.encode("utf-8")) > 72:
            raise ValueError("Password must not exceed 72 bytes.")
        return v


class RefreshTokenRequest(BaseModel):
    refresh_token: str = Field(..., min_length=16, max_length=2048)


class LogoutRequest(BaseModel):
    refresh_token: Optional[str] = None


class GoogleLoginRequest(BaseModel):
    id_token: str = Field(..., min_length=16, max_length=4096)


@router.post("/register", response_model=UserOut, status_code=status.HTTP_201_CREATED)
def register(
    user_in: UserRegister,
    request: Request,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    """
    Public Registration Endpoint: Strictly restricted to Student accounts only.
    Emails are normalized to lowercase; guardian invitations store hashed tokens only
    and dispatch email after commit.
    """
    client_ip = request.client.host if request.client else "127.0.0.1"
    if not redis_client.check_rate_limit(f"register_ip:{client_ip}", max_requests=10, window_seconds=3600):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many registration attempts. Please try again later.",
        )

    validate_password_complexity(user_in.password)
    email_clean = normalize_email(str(user_in.email))

    existing_user = db.query(User).filter(func.lower(User.email) == email_clean).first()
    if existing_user:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email already registered",
        )

    if not user_in.date_of_birth:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Date of birth is required for student registration",
        )

    age_res = StudentAgePolicy.validate_student_age(user_in.date_of_birth)
    if not age_res["is_eligible"]:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=age_res["reason"],
        )

    user = User(
        email=email_clean,
        password_hash=get_password_hash(user_in.password),
        role="student",
        first_name=user_in.first_name.strip(),
        last_name=user_in.last_name.strip(),
        is_verified=False,
        email_verified=False,
        identity_verified=False,
        school_id=None,
        account_status="ACTIVE",
    )
    db.add(user)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Email already registered")

    profile = StudentProfile(
        user_id=user.id,
        school_id=None,
        class_id=None,
        grade_level=user_in.grade_level or 10,
        board=user_in.board or "CBSE",
        date_of_birth=user_in.date_of_birth,
        onboarding_status="PENDING",
        parental_consent_status="PENDING",
        interests=[],
        learning_preference=[],
    )
    db.add(profile)

    guardian_email_to_send = None
    raw_invitation_token = None
    if user_in.parent_email:
        guardian_email_to_send = normalize_email(str(user_in.parent_email))
        raw_invitation_token = secrets.token_urlsafe(32)
        invitation = PendingGuardianInvitation(
            student_user_id=user.id,
            guardian_email=guardian_email_to_send,
            invitation_token=_hash_token(raw_invitation_token),  # Hash stored, never plaintext
            status="pending",
            expires_at=datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=7),
        )
        db.add(invitation)

    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Email already registered")
    db.refresh(user)

    # Dispatch guardian invitation strictly AFTER commit succeeds
    if guardian_email_to_send and raw_invitation_token:
        student_name = f"{user.first_name} {user.last_name}".strip()
        background_tasks.add_task(
            email_service.send_guardian_invitation_email,
            guardian_email=guardian_email_to_send,
            student_name=student_name,
            invitation_token=raw_invitation_token,
        )

    return user


@router.post("/register-parent", response_model=UserOut, status_code=status.HTTP_201_CREATED)
def register_parent(parent_in: ParentRegister, request: Request, db: Session = Depends(get_db)):
    """
    Direct Parent Registration Endpoint.
    Does NOT self-verify email or identity; verification flags remain False until verified.
    """
    client_ip = request.client.host if request.client else "127.0.0.1"
    if not redis_client.check_rate_limit(f"register_parent_ip:{client_ip}", max_requests=10, window_seconds=3600):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many registration attempts. Please try again later.",
        )

    validate_password_complexity(parent_in.password)
    email_clean = normalize_email(str(parent_in.email))

    existing_user = db.query(User).filter(func.lower(User.email) == email_clean).first()
    if existing_user:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email already registered",
        )

    parent_pin_hash = get_password_hash(parent_in.parent_pin) if parent_in.parent_pin else None

    user = User(
        email=email_clean,
        password_hash=get_password_hash(parent_in.password),
        role="parent",
        first_name=parent_in.first_name.strip(),
        last_name=parent_in.last_name.strip(),
        is_verified=False,
        email_verified=False,
        identity_verified=False,
        account_status="ACTIVE",
        parent_pin_hash=parent_pin_hash,
    )
    db.add(user)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Email already registered")
    db.refresh(user)
    return user


@router.post("/activate-invite", response_model=Token)
def activate_invitation(req: InviteActivationRequest, response: Response, db: Session = Depends(get_db)):
    """
    Staff / Guardian Invitation Activation Endpoint with atomic single-use conditional UPDATE.
    Tokens are verified exclusively against their SHA-256 hash.
    """
    validate_password_complexity(req.password)
    token_hash = _hash_token(req.token)
    now_utc = datetime.datetime.now(datetime.timezone.utc)

    # 1. Check database-backed PendingGuardianInvitation (hashed token)
    guardian_inv = db.query(PendingGuardianInvitation).filter(
        PendingGuardianInvitation.invitation_token == token_hash,
    ).first()

    if guardian_inv:
        if guardian_inv.status != "pending":
            raise HTTPException(status_code=400, detail="Guardian invitation has already been used or expired.")
        exp = guardian_inv.expires_at
        if exp and exp.tzinfo is None:
            exp = exp.replace(tzinfo=datetime.timezone.utc)
        if exp and exp < now_utc:
            guardian_inv.status = "expired"
            db.commit()
            raise HTTPException(status_code=400, detail="Guardian invitation has expired. Please request a new invite.")

        # Atomic conditional claim to prevent double activation races
        claimed = (
            db.query(PendingGuardianInvitation)
            .filter(
                PendingGuardianInvitation.id == guardian_inv.id,
                PendingGuardianInvitation.status == "pending",
            )
            .update({"status": "accepted"}, synchronize_session=False)
        )
        if claimed != 1:
            db.rollback()
            raise HTTPException(status_code=400, detail="Guardian invitation has already been used.")

        g_email = normalize_email(guardian_inv.guardian_email)
        parent = db.query(User).filter(func.lower(User.email) == g_email).first()
        if not parent:
            parent = User(
                email=g_email,
                password_hash=get_password_hash(req.password),
                role="parent",
                first_name=(req.first_name or "Guardian").strip(),
                last_name=(req.last_name or "Parent").strip(),
                is_verified=False,
                email_verified=True,  # Proved inbox control by redeeming emailed token
                identity_verified=False,
                account_status="ACTIVE",
            )
            db.add(parent)
            db.flush()
        else:
            parent.email_verified = True
            if req.first_name and not parent.first_name:
                parent.first_name = req.first_name.strip()
            if req.last_name and not parent.last_name:
                parent.last_name = req.last_name.strip()

        existing_link = db.execute(
            parent_student_links.select().where(
                (parent_student_links.c.parent_user_id == parent.id)
                & (parent_student_links.c.student_user_id == guardian_inv.student_user_id)
            )
        ).first()
        if not existing_link:
            db.execute(
                parent_student_links.insert().values(
                    parent_user_id=parent.id,
                    student_user_id=guardian_inv.student_user_id,
                    is_verified=False,
                )
            )

        db.commit()
        db.refresh(parent)

        access_token = create_access_token(
            data={"sub": parent.email, "role": parent.role},
            token_version=parent.token_version,
        )
        refresh_token = create_refresh_token(parent)
        _set_refresh_cookie(response, refresh_token)
        return {
            "access_token": access_token,
            "refresh_token": refresh_token,
            "token_type": "bearer",
            "role": parent.role,
            "user_id": parent.id,
            "user": parent,
        }

    # 2. Check Authoritative Staff Invitation Record via SHA-256 token hash
    invitation = db.query(StaffInvitation).filter(StaffInvitation.token_hash == token_hash).first()
    if not invitation:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or expired invitation token.",
        )

    if invitation.status == "REVOKED":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This invitation has been revoked by an administrator.",
        )
    exp = invitation.expires_at
    if exp.tzinfo is None:
        exp = exp.replace(tzinfo=datetime.timezone.utc)
    if exp < now_utc:
        invitation.status = "EXPIRED"
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invitation token has expired.",
        )
    if invitation.status != "PENDING":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invitation token has already been used or is inactive.",
        )

    # Atomic conditional claim to guarantee single-use under concurrency
    claimed = (
        db.query(StaffInvitation)
        .filter(StaffInvitation.id == invitation.id, StaffInvitation.status == "PENDING")
        .update({"status": "ACCEPTED", "accepted_at": now_utc}, synchronize_session=False)
    )
    if claimed != 1:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invitation token has already been used or is inactive.",
        )

    user = db.query(User).filter(User.id == invitation.user_id).first()
    if not user:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User account not found.")

    user.password_hash = get_password_hash(req.password)
    if req.first_name:
        user.first_name = req.first_name.strip()
    if req.last_name:
        user.last_name = req.last_name.strip()
    user.is_verified = True
    user.email_verified = True
    user.account_status = "ACTIVE"

    db.commit()
    db.refresh(user)

    redis_client.delete(f"invite_token_hash:{token_hash}")

    access_token = create_access_token(
        data={"sub": user.email, "role": user.role},
        token_version=user.token_version,
    )
    refresh_token = create_refresh_token(user)
    _set_refresh_cookie(response, refresh_token)
    return {
        "access_token": access_token,
        "refresh_token": refresh_token,
        "token_type": "bearer",
        "role": user.role,
        "user_id": user.id,
        "user": user,
    }


@router.post("/login", response_model=Token)
def login(credentials: UserLogin, request: Request, response: Response, db: Session = Depends(get_db)):
    client_ip = request.client.host if request.client else "127.0.0.1"
    if not redis_client.check_rate_limit(f"login_ip:{client_ip}", max_requests=30, window_seconds=900):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many login attempts from this network. Please try again in 15 minutes.",
        )

    email_key = normalize_email(str(credentials.email))
    # Scope account lockout by email AND IP to prevent remote attackers locking out victims
    rate_key = f"login_fail:{email_key}:{client_ip}"
    attempts = int(redis_client.get(rate_key) or 0)
    if attempts >= 8:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many failed login attempts. Please try again in 15 minutes.",
        )

    user = db.query(User).filter(func.lower(User.email) == email_key).first()
    if not user or not user.password_hash or not verify_password(credentials.password, user.password_hash):
        redis_client.incrby(rate_key, 1, ttl_seconds=900)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    redis_client.delete(rate_key)

    # Transparently upgrade legacy PBKDF2 or bcrypt hashes when stronger KDF (e.g. Argon2id) is active
    if password_needs_rehash(user.password_hash):
        try:
            user.password_hash = get_password_hash(credentials.password)
            db.commit()
        except Exception:
            db.rollback()

    if user.role in ("teacher", "school_admin") and not user.is_verified:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Staff account activation is pending. Please activate your account via the invitation link sent to your email.",
        )

    if user.account_status != "ACTIVE":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account is not active.",
        )

    access_token = create_access_token(
        data={"sub": user.email, "role": user.role},
        token_version=user.token_version,
    )
    refresh_token = create_refresh_token(user)
    _set_refresh_cookie(response, refresh_token)
    return {
        "access_token": access_token,
        "refresh_token": refresh_token,
        "token_type": "bearer",
        "role": user.role,
        "user_id": user.id,
        "user": user,
    }


@router.post("/refresh", response_model=Token)
def refresh_access_token(
    request: Request,
    response: Response,
    req: Optional[RefreshTokenRequest] = None,
    db: Session = Depends(get_db),
):
    """
    Rotates a valid refresh token (accepted from HttpOnly cookie or JSON body)
    and issues a new short-lived access token + rotated HttpOnly refresh cookie.
    """
    cookie_token = request.cookies.get(settings.REFRESH_COOKIE_NAME)
    raw_refresh = (req.refresh_token if req and req.refresh_token else None) or cookie_token
    if not raw_refresh:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token missing. Please sign in again.",
        )

    # Enforce Origin check when relying on ambient HttpOnly cookie
    if not (req and req.refresh_token) and cookie_token:
        _verify_cookie_csrf_origin(request)

    if is_token_revoked(raw_refresh):
        _clear_refresh_cookie(response)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token has been revoked. Please sign in again.",
        )

    try:
        payload = _decode_jwt(raw_refresh)
    except jwt.PyJWTError:
        _clear_refresh_cookie(response)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired refresh token.",
        )

    if payload.get("scope") != "refresh":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Token is not a refresh token.",
        )

    email = normalize_email(payload.get("sub", ""))
    user = db.query(User).filter(func.lower(User.email) == email).first()
    if not user or user.account_status != "ACTIVE":
        _clear_refresh_cookie(response)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Account unavailable.")

    token_version = payload.get("token_version")
    if token_version is None or int(token_version) < (user.token_version or 1):
        _clear_refresh_cookie(response)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session revoked. Please sign in again.")

    # Revoke used refresh token (rotation)
    revoke_token(raw_refresh, ttl_seconds=settings.REFRESH_TOKEN_EXPIRE_DAYS * 86400)
    next_refresh = create_refresh_token(user)
    _set_refresh_cookie(response, next_refresh)

    return {
        "access_token": create_access_token(
            data={"sub": user.email, "role": user.role},
            token_version=user.token_version,
        ),
        "refresh_token": next_refresh,
        "token_type": "bearer",
        "role": user.role,
        "user_id": user.id,
        "user": user,
    }


@router.post("/forgot-password")
def forgot_password(
    req: ForgotPasswordRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    """
    Dispatches a 15-minute password reset link asynchronously to minimize timing oracles.
    Stores only the SHA-256 hash of the reset token in Redis.
    """
    email_clean = normalize_email(str(req.email))
    rate_key = f"forgot_pwd_rate:{email_clean}"
    if not redis_client.check_rate_limit(rate_key, max_requests=5, window_seconds=900):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many password reset requests. Please try again in 15 minutes.",
        )

    user = db.query(User).filter(func.lower(User.email) == email_clean).first()
    if user:
        reset_token = secrets.token_urlsafe(32)
        token_hash = _hash_token(reset_token)
        redis_client.set(f"pwd_reset_hash:{token_hash}", user.id, ex=900)
        background_tasks.add_task(
            email_service.send_password_reset_email,
            recipient_email=user.email,
            recipient_name=user.first_name or "Student/Educator",
            reset_token=reset_token,
        )

    return {
        "status": "request_processed",
        "message": "If an account with this email exists, a password reset link has been dispatched to your inbox.",
    }


@router.post("/reset-password")
def reset_password(req: ResetPasswordRequest, db: Session = Depends(get_db)):
    """
    Redeems a valid password reset token (matched by SHA-256 hash), updates the password,
    and increments token_version to invalidate all existing active JWT sessions.
    """
    validate_password_complexity(req.new_password)
    token_hash = _hash_token(req.token)
    user_id = redis_client.get(f"pwd_reset_hash:{token_hash}")

    if not user_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or expired password reset token.",
        )

    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User account not found.")

    user.password_hash = get_password_hash(req.new_password)
    user.token_version = (user.token_version or 1) + 1
    user.password_changed_at = datetime.datetime.now(datetime.timezone.utc)
    db.commit()

    redis_client.delete(f"pwd_reset_hash:{token_hash}")
    redis_client.delete_pattern(f"login_fail:{normalize_email(user.email)}:*")

    return {
        "status": "password_reset_success",
        "message": "Your password has been successfully reset. All previous sessions have been invalidated. Please log in with your new password.",
    }


@router.post("/logout")
def logout_user(
    request: Request,
    response: Response,
    body: Optional[LogoutRequest] = None,
    current_user: User = Depends(get_current_user),
    token: str = Depends(oauth2_scheme),
):
    """Terminates active session, blacklists access & refresh JWTs in Redis, and clears HttpOnly cookie."""
    revoke_token(token, ttl_seconds=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60 + 60)
    if body and body.refresh_token:
        revoke_token(body.refresh_token, ttl_seconds=settings.REFRESH_TOKEN_EXPIRE_DAYS * 86400)
    cookie_rt = request.cookies.get(settings.REFRESH_COOKIE_NAME)
    if cookie_rt:
        revoke_token(cookie_rt, ttl_seconds=settings.REFRESH_TOKEN_EXPIRE_DAYS * 86400)
    _clear_refresh_cookie(response)
    return {
        "status": "success",
        "message": f"Session for {current_user.email} successfully terminated and token revoked.",
    }


@router.get("/me", response_model=Dict[str, Any])
def get_current_user_profile(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    prof = None
    if current_user.student_profile:
        sp = current_user.student_profile
        effective_grade = sp.school_class.grade_level if sp.school_class else sp.grade_level
        prof = {
            "board": sp.board,
            "grade_level": effective_grade,
            "section": sp.school_class.section_name if sp.school_class else None,
            "interests": sp.interests or [],
            "learning_preference": sp.learning_preference or [],
            "onboarding_status": sp.onboarding_status or "PENDING",
            "parental_consent_status": sp.parental_consent_status or "PENDING",
            "xp_score": sp.xp_score,
            "streak_count": sp.streak_count,
            "date_of_birth": str(sp.date_of_birth) if sp.date_of_birth else None,
        }

    return {
        "id": current_user.id,
        "email": current_user.email,
        "role": current_user.role,
        "first_name": current_user.first_name,
        "last_name": current_user.last_name,
        "is_verified": current_user.is_verified,
        "email_verified": bool(current_user.email_verified),
        "school": current_user.school.name if current_user.school else None,
        "created_at": current_user.created_at,
        "student_profile": prof,
    }


@router.post("/google", response_model=Token)
def login_with_google(
    payload: GoogleLoginRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
):
    """
    Google OAuth sign-in, disabled by default (GOOGLE_OAUTH_ENABLED=false) until
    GOOGLE_CLIENT_ID is configured. Verifies ID token locally via Google JWKS.
    """
    if not settings.GOOGLE_OAUTH_ENABLED:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Google sign-in is disabled.",
        )

    client_ip = request.client.host if request.client else "127.0.0.1"
    if not redis_client.check_rate_limit(f"google_login_ip:{client_ip}", max_requests=20, window_seconds=900):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many sign-in attempts. Please try again later.",
        )

    token_info = verify_google_id_token(payload.id_token)
    if not token_info:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid Google ID Token",
        )

    email_verified = token_info.get("email_verified")
    if email_verified is not True:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Google account email is not verified.",
        )

    email = normalize_email(token_info.get("email", ""))
    google_id = token_info.get("sub")
    if not email or not google_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Incomplete Google ID token claims.")

    first_name = token_info.get("given_name", "Google")
    last_name = token_info.get("family_name", "User")

    user = db.query(User).filter((User.google_id == google_id) | (func.lower(User.email) == email)).first()

    if not user:
        user = User(
            email=email,
            google_id=google_id,
            password_hash=None,
            role="student",
            first_name=first_name,
            last_name=last_name,
            is_verified=False,
            email_verified=True,
            identity_verified=False,
            school_id=None,
            account_status="ACTIVE",
        )
        db.add(user)
        db.flush()

        profile = StudentProfile(
            user_id=user.id,
            school_id=None,
            class_id=None,
            board="CBSE",
            date_of_birth=None,
            onboarding_status="PENDING",
            parental_consent_status="PENDING",
            interests=[],
            learning_preference=[],
        )
        db.add(profile)
        db.commit()
        db.refresh(user)
    else:
        if user.account_status != "ACTIVE":
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Account is not active.")
        if not user.google_id:
            user.google_id = google_id
            db.commit()

    access_token = create_access_token(
        data={"sub": user.email, "role": user.role},
        token_version=user.token_version,
    )
    refresh_token = create_refresh_token(user)
    _set_refresh_cookie(response, refresh_token)
    return {
        "access_token": access_token,
        "refresh_token": refresh_token,
        "token_type": "bearer",
        "role": user.role,
        "user_id": user.id,
        "user": user,
    }
