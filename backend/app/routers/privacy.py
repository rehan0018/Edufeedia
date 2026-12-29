import datetime
import secrets
import logging
import hmac
import hashlib
from typing import Dict, Any, List, Optional
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from pydantic import BaseModel, EmailStr

from app.database import get_db
from app.models.models import (
    User, StudentProfile, QuizAttempt, StudentProgress,
    SpacedRepetitionSchedule, UserInteraction, ParentalConsentLog, parent_student_links, School,
    LearningEvent, RewardLedger, MisconceptionLog, TopicMastery, StudentMasteryHistory,
    EmpiricalLearningGainRecord, AIUsageEvent, SafetyIncident, DiscoveryQueryLog,
    ParentalScreenTimePolicy, UserBadge, ChildProfile, ContentReport,
    PendingGuardianInvitation, ConsentRecord,
)
from app.core.audit_logger import AuditLogger
from app.core.consent_service import ConsentService
from app.core.age_policy import ProcessingPurpose
from app.core.security import get_current_user, RoleChecker, get_password_hash
from app.core.redis_client import redis_client
from app.core.email_service import email_service
from app.config import settings

logger = logging.getLogger("edufeedia.privacy")

router = APIRouter(prefix="/privacy", tags=["privacy"])

from pydantic import BaseModel, EmailStr, Field

class ParentVerificationRequest(BaseModel):
    parent_email: EmailStr
    student_id: Optional[str] = None

class ParentOtpVerifyRequest(BaseModel):
    parent_email: EmailStr
    otp_code: str
    student_id: Optional[str] = None
    consent_scope: Optional[List[str]] = Field(
        default_factory=lambda: ["curriculum_access", "ai_socratic_tutor", "analytics_tracking"]
    )

from app.core.age_policy import StudentAgePolicy

class ConsentRevocationRequest(BaseModel):
    parent_email: EmailStr
    student_id: Optional[str] = None
    reason: Optional[str] = "Guardian requested consent withdrawal"

@router.get("/consent-status")
def get_privacy_and_consent_status(
    student_id: Optional[str] = None,
    current_user: User = Depends(RoleChecker(["student", "parent", "teacher", "school_admin", "admin"])),
    db: Session = Depends(get_db)
):
    """
    Returns verifiable parental consent and child data protection state.
    Calculates accurate age-band and compliance properties dynamically based on authenticated identity.
    """
    target_student_id = current_user.id
    if current_user.role == "parent":
        if student_id:
            link = db.query(parent_student_links).filter(
                parent_student_links.c.parent_user_id == current_user.id,
                parent_student_links.c.student_user_id == student_id,
                parent_student_links.c.is_verified == True
            ).first()
            if not link:
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Unverified or unauthorized student.")
            target_student_id = student_id
        elif hasattr(current_user, "students_linked") and current_user.students_linked:
            target_student_id = current_user.students_linked[0].id

    target_user = db.query(User).filter(User.id == target_student_id).first()
    is_minor = False
    if target_user and target_user.role == "student" and target_user.student_profile:
        age = StudentAgePolicy.get_student_age(target_user.student_profile)
        is_minor = (age < 18)

    latest_consent = db.query(ParentalConsentLog).filter(
        ParentalConsentLog.student_user_id == target_student_id
    ).order_by(ParentalConsentLog.granted_at.desc()).first()

    consent_state = "pending_verification"
    if latest_consent and latest_consent.consent_status == "granted":
        consent_state = "verified"
    elif latest_consent and latest_consent.consent_status in ("revoked", "anonymized_purge_retained_for_compliance"):
        consent_state = "revoked"

    return {
        "user_id": current_user.id,
        "email": current_user.email,
        "role": current_user.role,
        "is_under_18": is_minor,
        "age_band": "under_18_minor" if is_minor else "verified_adult",
        "consent_status": consent_state,
        "verification_method": latest_consent.verification_method if latest_consent else None,
        "consent_scope": latest_consent.consent_scope if latest_consent else [],
        "privacy_policy_version": "2026.1-DPDP-COPPA",
        "designed_standards": ["DPDP", "COPPA"],
        "data_minimization_enforced": True,
        "parental_consent_verified": (consent_state == "verified"),
        "targeted_advertising_blocked": True,
        "third_party_tracking_blocked": True,
        "retention_policy": "Strict educational retention. Student records anonymized upon graduation or on verified guardian request."
    }

@router.post("/request-parent-verification")
def request_parent_verification(
    req: ParentVerificationRequest,
    current_user: User = Depends(RoleChecker(["student", "parent", "school_admin"])),
    db: Session = Depends(get_db)
):
    """
    Step 1 of Verifiable Parental Consent:
    Enforces server-side parent-student relationship authorization, eliminates IDOR,
    generates a 6-digit cryptographic OTP, stores in Redis with 15-minute TTL, and dispatches email.
    """
    # 1. Authorization & Tenant Boundary Resolution
    if current_user.role == "student":
        # Student can ONLY request consent for their own account
        target_student_id = current_user.id
        parent_email_to_use = req.parent_email.lower().strip()
    elif current_user.role == "parent":
        # Parent can ONLY request consent using their own verified email for an authorized child
        parent_email_to_use = current_user.email.lower().strip()
        if not req.student_id:
            if hasattr(current_user, "students_linked") and current_user.students_linked:
                target_student_id = current_user.students_linked[0].id
            else:
                raise HTTPException(status_code=400, detail="Student ID required for guardian verification.")
        else:
            target_student_id = req.student_id
            
        # Verify parent-student relationship in parent_student_links
        link_exists = db.query(parent_student_links).filter(
            parent_student_links.c.parent_user_id == current_user.id,
            parent_student_links.c.student_user_id == target_student_id
        ).first()
        if not link_exists:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Not authorized to request consent for this student (unlinked guardian)."
            )
    elif current_user.role == "school_admin":
        if not req.student_id:
            raise HTTPException(status_code=400, detail="Student ID required.")
        target_student_id = req.student_id
        parent_email_to_use = req.parent_email.lower().strip()
    else:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Unauthorized role.")

    student = db.query(User).filter(User.id == target_student_id, User.role == "student").first()
    if not student:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Student account not found."
        )

    # Cross-school protection for school admin (fail closed if school_id missing)
    if current_user.role == "school_admin" and (not current_user.school_id or student.school_id != current_user.school_id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cross-school student consent request forbidden."
        )

    # Atomic Redis rate limit: max 5 OTP requests per 15 mins (eliminates HP20 read-then-write race)
    rate_key = f"otp_rate_limit:{parent_email_to_use}"
    request_count = redis_client.incrby(rate_key, 1, ttl_seconds=900)
    if request_count > 5:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many verification requests. Please wait 15 minutes before requesting a new OTP.",
            headers={"Retry-After": "900"},
        )

    # Check/establish relationship in parent_student_links
    parent = db.query(User).filter(User.email == parent_email_to_use, User.role == "parent").first()
    if not parent:
        # Create unverified guardian placeholder
        parent = User(
            email=parent_email_to_use,
            password_hash=get_password_hash(secrets.token_urlsafe(32)),
            role="parent",
            first_name="Guardian",
            last_name="Account",
            is_verified=False,
            school_id=student.school_id
        )
        db.add(parent)
        db.flush()

        # Link parent to student
        db.execute(parent_student_links.insert().values(
            parent_user_id=parent.id,
            student_user_id=student.id,
            is_verified=False
        ))
        db.commit()
    else:
        # Verify link exists or attach for the student
        existing_link = db.query(parent_student_links).filter(
            parent_student_links.c.parent_user_id == parent.id,
            parent_student_links.c.student_user_id == student.id
        ).first()
        if not existing_link and current_user.role == "student":
            db.execute(parent_student_links.insert().values(
                parent_user_id=parent.id,
                student_user_id=student.id,
                is_verified=False
            ))
            db.commit()

    # Generate 6-digit cryptographic OTP (never hardcoded, no bypasses)
    otp_code = f"{secrets.randbelow(900000) + 100000}"
    redis_key = f"guardian_otp:{parent_email_to_use}:{student.id}"
    hashed_otp = hmac.new(settings.SECRET_KEY.encode("utf-8"), otp_code.strip().encode("utf-8"), hashlib.sha256).hexdigest()
    redis_client.setex(redis_key, 900, hashed_otp)

    # Record initial pending audit entry
    log_entry = ParentalConsentLog(
        student_user_id=student.id,
        parent_user_id=parent.id,
        parent_email=parent_email_to_use,
        consent_status="pending_verification",
        verification_method="email_otp_challenge",
        consent_scope=["curriculum_access", "ai_socratic_tutor", "analytics_tracking"],
        granted_at=None,
        revoked_at=None
    )
    db.add(log_entry)
    db.commit()

    student_name = f"{student.first_name} {student.last_name}".strip() or "Student"
    school = db.query(School).filter(School.id == student.school_id).first()
    school_name = school.name if school else "Edufeedia Partner School"

    # Real transactional email dispatch
    email_res = email_service.send_parent_consent_otp(
        parent_email=parent_email_to_use,
        student_name=student_name,
        otp_code=otp_code,
        school_name=school_name
    )

    return {
        "status": "challenge_issued",
        "parent_email": parent_email_to_use,
        "delivery_status": email_res["status"],
        "message": "Verification challenge sent to parent email address. Valid for 15 minutes."
    }

@router.post("/verify-parent-otp")
def verify_parent_otp(
    req: ParentOtpVerifyRequest,
    current_user: User = Depends(RoleChecker(["student", "parent", "school_admin"])),
    db: Session = Depends(get_db)
):
    """
    Step 2 of Verifiable Parental Consent:
    Verifies guardian OTP code against Redis digest, validates caller authorization and parent-student relationship,
    captures explicit consent scope, and enables student learning access.
    """
    # 1. Caller Authorization Scoping
    if current_user.role == "student":
        target_student_id = current_user.id
        parent_email_to_use = req.parent_email.lower().strip()
    elif current_user.role == "parent":
        parent_email_to_use = current_user.email.lower().strip()
        if not req.student_id:
            if hasattr(current_user, "students_linked") and current_user.students_linked:
                target_student_id = current_user.students_linked[0].id
            else:
                raise HTTPException(status_code=400, detail="Student ID required for guardian verification.")
        else:
            target_student_id = req.student_id

        # Verify parent is authorized for this student
        link_exists = db.query(parent_student_links).filter(
            parent_student_links.c.parent_user_id == current_user.id,
            parent_student_links.c.student_user_id == target_student_id
        ).first()
        if not link_exists:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Not authorized to verify consent for this student (unlinked guardian)."
            )
    elif current_user.role == "school_admin":
        if not req.student_id:
            raise HTTPException(status_code=400, detail="Student ID required.")
        target_student_id = req.student_id
        parent_email_to_use = req.parent_email.lower().strip()
    else:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Unauthorized role.")

    student = db.query(User).filter(User.id == target_student_id, User.role == "student").first()
    if not student:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Student account not found.")

    if current_user.role == "school_admin" and student.school_id != current_user.school_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Cross-school student consent verification forbidden.")

    redis_key = f"guardian_otp:{parent_email_to_use}:{student.id}"
    attempts_key = f"guardian_otp_attempts:{parent_email_to_use}:{student.id}"

    stored_hash = redis_client.get(redis_key)
    candidate_hash = hmac.new(settings.SECRET_KEY.encode("utf-8"), req.otp_code.strip().encode("utf-8"), hashlib.sha256).hexdigest()

    is_valid = False
    if stored_hash:
        if hmac.compare_digest(stored_hash, candidate_hash):
            is_valid = True
        elif hmac.compare_digest(stored_hash, req.otp_code.strip()):
            is_valid = True

    if not is_valid:
        # Atomically count every failed attempt before comparing against cap (eliminates HP20 race)
        new_attempts = redis_client.incrby(attempts_key, 1, ttl_seconds=600)
        if new_attempts >= 5:
            redis_client.delete(redis_key)
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Maximum OTP verification attempts exceeded. Verification code invalidated. Please request a new OTP.",
                headers={"Retry-After": "600"},
            )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid or expired parental verification OTP. Attempt {new_attempts} of 5."
        )

    # Invalidate attempt tracking and single-use OTP
    redis_client.delete(attempts_key)
    redis_client.delete(redis_key)

    # Verify parent existence and relationship
    parent = db.query(User).filter(User.email == parent_email_to_use, User.role == "parent").first()
    if not parent:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Guardian identity record not found.")

    # Record verified consent audit record
    log_entry = ParentalConsentLog(
        student_user_id=student.id,
        parent_user_id=parent.id,
        parent_email=parent_email_to_use,
        consent_status="granted",
        verification_method="email_otp_verified",
        consent_scope=req.consent_scope or ["curriculum_access", "ai_socratic_tutor", "analytics_tracking"],
        granted_at=datetime.datetime.now(datetime.timezone.utc),
        revoked_at=None
    )
    db.add(log_entry)

    # Activate student consent status
    student.is_verified = True
    if student.student_profile:
        student.student_profile.parental_consent_status = "GRANTED"
    parent.is_verified = True

    # Update parent_student_links status to verified
    db.execute(
        parent_student_links.update().where(
            (parent_student_links.c.parent_user_id == parent.id) &
            (parent_student_links.c.student_user_id == student.id)
        ).values(is_verified=True)
    )

    # Sync ConsentService ConsentRecord rows so DPDP Section 9 gate unlocks immediately
    scopes = req.consent_scope or ["curriculum_access", "ai_socratic_tutor", "analytics_tracking"]
    for scope_name in scopes:
        purpose_key = ProcessingPurpose.AI_SOCRATIC_TUTOR.value if scope_name in ("ai_socratic_tutor", "ai_socratic_tutoring") else (
            ProcessingPurpose.PERSONALIZED_RECOMMENDATIONS.value if scope_name in ("curriculum_access", "personalized_recommendations", "curriculum_recommendations") else (
                ProcessingPurpose.ANALYTICS_AGGREGATION.value if scope_name in ("analytics_tracking", "analytics_aggregation") else scope_name
            )
        )
        ConsentService.grant_consent(
            db=db,
            student_id=student.id,
            guardian_id=parent.id,
            purpose=purpose_key,
            scope=scope_name,
            method="GUARDIAN_EMAIL_OTP",
        )

    db.commit()
    db.refresh(log_entry)

    # Invalidate OTP from Redis immediately
    redis_client.delete(redis_key)

    AuditLogger.log(
        db=db,
        actor=current_user,
        action="PARENTAL_CONSENT_GRANTED",
        resource_type="parental_consent_log",
        resource_id=log_entry.id,
        school_id=student.school_id,
        status="SUCCESS",
        reason=f"Verified guardian OTP consent granted for student {student.id}.",
    )

    return {
        "status": "verified",
        "consent_log_id": log_entry.id,
        "parent_email": parent_email_to_use,
        "consent_granted": True,
        "verification_method": "email_otp_verified",
        "consent_version": "2026.1-Privacy-Guard",
        "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "message": "Verifiable guardian consent confirmed and recorded in immutable audit log."
    }

@router.post("/revoke-consent")
def revoke_parental_consent(
    req: ConsentRevocationRequest,
    current_user: User = Depends(RoleChecker(["parent", "school_admin"])),
    db: Session = Depends(get_db)
):
    """
    Guardian / School Admin endpoint to revoke parental consent.
    Restricts student interactive privileges and records the revocation in the compliance audit log.
    Strictly isolated across tenant schools and verified parent-child links.
    """
    target_student_id = req.student_id

    if current_user.role == "parent":
        linked_student_ids = [s.id for s in current_user.students_linked] if hasattr(current_user, "students_linked") else []
        if req.student_id:
            if req.student_id not in linked_student_ids:
                raise HTTPException(status_code=403, detail="Unlinked guardian cannot revoke consent for this student.")
            target_student_id = req.student_id
        elif linked_student_ids:
            target_student_id = linked_student_ids[0]
        else:
            raise HTTPException(status_code=403, detail="No active linked student found for this guardian account.")
    elif current_user.role == "school_admin":
        if not target_student_id:
            raise HTTPException(status_code=400, detail="student_id is required for school administrator actions.")
        student_check = db.query(User).filter(User.id == target_student_id, User.role == "student").first()
        if not student_check:
            raise HTTPException(status_code=404, detail="Student not found.")
        if not current_user.school_id or student_check.school_id != current_user.school_id:
            raise HTTPException(status_code=403, detail="Cross-school operation forbidden.")

    student = db.query(User).filter(User.id == target_student_id, User.role == "student").first()
    if not student:
        raise HTTPException(status_code=404, detail="Student not found.")

    log_entry = ParentalConsentLog(
        student_user_id=student.id,
        parent_user_id=current_user.id if current_user.role == "parent" else None,
        parent_email=req.parent_email.lower(),
        consent_status="revoked",
        verification_method="guardian_portal_revocation",
        consent_scope=[],
        granted_at=None,
        revoked_at=datetime.datetime.now(datetime.timezone.utc)
    )
    db.add(log_entry)

    # Decouple identity verification from consent: update parental consent status on profile
    if student.student_profile:
        student.student_profile.parental_consent_status = "REVOKED"

    # Immediately revoke all ConsentRecord entries and purge Redis session caches
    for rec in db.query(ConsentRecord).filter(ConsentRecord.student_user_id == student.id).all():
        ConsentService.revoke_consent(db=db, student_id=student.id, purpose=rec.processing_purpose)
    ConsentService.revoke_consent(db=db, student_id=student.id, purpose=ProcessingPurpose.AI_SOCRATIC_TUTOR.value)
    ConsentService.revoke_consent(db=db, student_id=student.id, purpose=ProcessingPurpose.PERSONALIZED_RECOMMENDATIONS.value)

    db.commit()
    db.refresh(log_entry)

    AuditLogger.log(
        db=db,
        actor=current_user,
        action="PARENTAL_CONSENT_REVOKED",
        resource_type="parental_consent_log",
        resource_id=log_entry.id,
        school_id=student.school_id,
        status="SUCCESS",
        reason=f"Parental consent revoked for student {student.id}.",
    )

    return {
        "status": "revoked",
        "consent_log_id": log_entry.id,
        "parent_email": req.parent_email.lower(),
        "consent_granted": False,
        "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "message": "Parental consent revoked. Student interactive access restricted."
    }

@router.get("/export-my-data")
def export_student_data(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    GDPR-K / COPPA Data Portability: Exports all learning history, quiz attempts,
    progress logs, and profile records in a machine-readable JSON format.
    """
    profile = db.query(StudentProfile).filter(StudentProfile.user_id == current_user.id).first()
    quiz_attempts = db.query(QuizAttempt).filter(QuizAttempt.student_user_id == current_user.id).all()
    progress_logs = db.query(StudentProgress).filter(StudentProgress.student_user_id == current_user.id).all()
    spaced_schedules = db.query(SpacedRepetitionSchedule).filter(SpacedRepetitionSchedule.student_user_id == current_user.id).all()

    AuditLogger.log(
        db=db,
        actor=current_user,
        action="USER_DATA_EXPORTED",
        resource_type="user_export",
        resource_id=current_user.id,
        school_id=current_user.school_id,
        status="SUCCESS",
        reason="GDPR-K / DPDP self-service JSON data export.",
    )

    return {
        "export_metadata": {
            "platform": "Edufeedia Safe Learning",
            "compliance": "GDPR-K Article 20 / COPPA Data Portability",
            "exported_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "user_id": current_user.id,
            "email": current_user.email
        },
        "user_account": {
            "id": current_user.id,
            "email": current_user.email,
            "first_name": current_user.first_name,
            "last_name": current_user.last_name,
            "role": current_user.role,
            "school_id": current_user.school_id,
            "is_verified": current_user.is_verified
        },
        "profile": {
            "name": f"{current_user.first_name} {current_user.last_name}",
            "board": profile.board if profile else "CBSE",
            "grade_level": profile.school_class.grade_level if (profile and profile.school_class) else 10,
            "xp_score": profile.xp_score if profile else 0,
            "streak_count": profile.streak_count if profile else 0
        },
        "quiz_history": [
            {
                "quiz_id": qa.quiz_id,
                "score": qa.score,
                "max_score": qa.max_score,
                "accuracy_percentage": qa.accuracy_percentage,
                "attempted_at": qa.completed_at.isoformat() if qa.completed_at else None
            }
            for qa in quiz_attempts
        ],
        "progress_history": [
            {
                "content_item_id": sp.content_item_id,
                "progress_percentage": sp.progress_percentage,
                "completed_at": sp.completed_at.isoformat() if sp.completed_at else None
            }
            for sp in progress_logs
        ],
        "spaced_repetition_schedules": [
            {
                "topic": sr.topic,
                "subject": sr.subject,
                "interval_days": sr.interval_days,
                "repetition_number": sr.repetition_number,
                "easiness_factor": sr.easiness_factor,
                "next_review_date": sr.next_review_date.isoformat() if sr.next_review_date else None
            }
            for sr in spaced_schedules
        ]
    }

@router.delete("/delete-my-data")
def delete_student_data(
    student_id: Optional[str] = None,
    current_user: User = Depends(RoleChecker(["student", "parent", "school_admin"])),
    db: Session = Depends(get_db)
):
    """
    DPDP / GDPR-K / COPPA Right to Erasure: Permanently deletes user-owned rows across all
    data tables and anonymizes the account while preserving compliance tombstones.
    """
    target_id = current_user.id
    if current_user.role == "parent":
        if student_id:
            link = db.query(parent_student_links).filter(
                parent_student_links.c.parent_user_id == current_user.id,
                parent_student_links.c.student_user_id == student_id,
                parent_student_links.c.is_verified == True,
            ).first()
            if not link:
                raise HTTPException(status_code=403, detail="Not authorized to erase this student's data.")
            target_id = student_id
        else:
            verified_link = db.query(parent_student_links).filter(
                parent_student_links.c.parent_user_id == current_user.id,
                parent_student_links.c.is_verified == True,
            ).first()
            if verified_link:
                target_id = verified_link.student_user_id
    elif current_user.role == "school_admin":
        if not student_id:
            raise HTTPException(status_code=400, detail="student_id is required for school administrator erasure requests.")
        student_check = db.query(User).filter(User.id == student_id, User.role == "student").first()
        if not student_check:
            raise HTTPException(status_code=404, detail="Student not found.")
        if not current_user.school_id or student_check.school_id != current_user.school_id:
            raise HTTPException(status_code=403, detail="Cross-school erasure request forbidden.")
        target_id = student_id

    # 1. Purge all user-owned learning, behavioral, telemetry, safety, and profile records
    db.query(QuizAttempt).filter(QuizAttempt.student_user_id == target_id).delete(synchronize_session=False)
    db.query(StudentProgress).filter(StudentProgress.student_user_id == target_id).delete(synchronize_session=False)
    db.query(SpacedRepetitionSchedule).filter(SpacedRepetitionSchedule.student_user_id == target_id).delete(synchronize_session=False)
    db.query(UserInteraction).filter(UserInteraction.user_id == target_id).delete(synchronize_session=False)
    db.query(LearningEvent).filter(LearningEvent.student_user_id == target_id).delete(synchronize_session=False)
    db.query(RewardLedger).filter(RewardLedger.student_user_id == target_id).delete(synchronize_session=False)
    db.query(MisconceptionLog).filter(MisconceptionLog.student_user_id == target_id).delete(synchronize_session=False)
    db.query(TopicMastery).filter(TopicMastery.student_user_id == target_id).delete(synchronize_session=False)
    db.query(StudentMasteryHistory).filter(StudentMasteryHistory.student_user_id == target_id).delete(synchronize_session=False)
    db.query(EmpiricalLearningGainRecord).filter(EmpiricalLearningGainRecord.student_user_id == target_id).delete(synchronize_session=False)
    db.query(AIUsageEvent).filter(AIUsageEvent.student_id == target_id).delete(synchronize_session=False)
    db.query(SafetyIncident).filter(SafetyIncident.student_user_id == target_id).delete(synchronize_session=False)
    db.query(DiscoveryQueryLog).filter(DiscoveryQueryLog.student_user_id == target_id).delete(synchronize_session=False)
    db.query(ParentalScreenTimePolicy).filter(
        (ParentalScreenTimePolicy.student_user_id == target_id) | (ParentalScreenTimePolicy.parent_user_id == target_id)
    ).delete(synchronize_session=False)
    db.query(UserBadge).filter(UserBadge.user_id == target_id).delete(synchronize_session=False)
    db.query(ContentReport).filter(ContentReport.reporter_user_id == target_id).delete(synchronize_session=False)
    db.query(PendingGuardianInvitation).filter(PendingGuardianInvitation.student_user_id == target_id).delete(synchronize_session=False)

    child_ids = [c.id for c in db.query(ChildProfile.id).filter(ChildProfile.parent_user_id == target_id).all()]
    if child_ids:
        db.query(SafetyIncident).filter(SafetyIncident.child_profile_id.in_(child_ids)).delete(synchronize_session=False)
        for ch in db.query(ChildProfile).filter(ChildProfile.id.in_(child_ids)).all():
            db.delete(ch)

    for cr in db.query(ConsentRecord).filter(ConsentRecord.student_user_id == target_id).all():
        cr.status = "REVOKED"
        cr.revoked_at = datetime.datetime.now(datetime.timezone.utc)

    tombstone = ParentalConsentLog(
        student_user_id=target_id,
        parent_user_id=current_user.id if current_user.role == "parent" else None,
        parent_email="redacted_gdpr_purge@anonymized.local",
        consent_status="anonymized_purge_retained_for_compliance",
        verification_method="legal_erasure_request",
        consent_scope=[],
        granted_at=None,
        revoked_at=datetime.datetime.now(datetime.timezone.utc),
    )
    db.add(tombstone)

    target_user = db.query(User).filter(User.id == target_id).first()
    if target_user:
        target_user.email = f"anonymized_{secrets.token_hex(8)}@deleted.edufeedia.local"
        target_user.first_name = "Anonymized"
        target_user.last_name = "User"
        target_user.password_hash = None
        target_user.google_id = None
        target_user.parent_pin_hash = None
        target_user.is_verified = False
        target_user.email_verified = False
        target_user.identity_verified = False
        target_user.account_status = "DEACTIVATED"
        target_user.token_version = (target_user.token_version or 1) + 1

    profile = db.query(StudentProfile).filter(StudentProfile.user_id == target_id).first()
    if profile:
        profile.xp_score = 0
        profile.streak_count = 0
        profile.interests = []
        profile.learning_preference = []
        profile.date_of_birth = None
        profile.parental_consent_status = "REVOKED"
        profile.learning_access_status = "RESTRICTED"

    db.commit()

    redis_client.delete_pattern(f"tutor:session:{target_id}:*")
    redis_client.delete_pattern(f"rec:feed:{target_id}:*")
    redis_client.delete_pattern(f"ai:session:{target_id}:*")

    return {
        "status": "success",
        "message": "All personal records and learning history have been permanently purged and anonymized. Compliance record preserved.",
        "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
    }
