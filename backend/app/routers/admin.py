import datetime
import hashlib
import secrets
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session, joinedload
from typing import Dict, Any, List, Optional

from app.database import get_db
from app.models.models import (
    User, StudentProfile, ContentItem, QuizAttempt, Quiz,
    UserInteraction, Flashcard, Badge, ClassAssignment, School, SchoolClass,
    StaffInvitation
)
from app.core.security import get_password_hash, RoleChecker, normalize_email
from app.core.tenant_scope import TenantScope
from app.core.audit_logger import AuditLogger
from sqlalchemy import func

router = APIRouter(prefix="/admin", tags=["admin"])

@router.get("/records")
def get_all_database_records(
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    current_user: User = Depends(RoleChecker(["school_admin", "admin"])),
    db: Session = Depends(get_db)
):
    """
    Returns live database records scoped strictly to the authenticated administrator's school tenant.
    Bounded with limit/offset pagination and eager joins to prevent unbounded scans and N+1 queries.
    """
    # 1. Users (scoped via TenantScope + bounded)
    users_db = (
        TenantScope.apply(db.query(User), User, current_user)
        .options(joinedload(User.school))
        .order_by(User.created_at.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )
    users_list = []
    for u in users_db:
        users_list.append({
            "id": u.id,
            "name": f"{u.first_name} {u.last_name}",
            "email": u.email,
            "role": u.role,
            "is_verified": u.is_verified,
            "school": u.school.name if u.school else "Partner School",
            "created_at": u.created_at.strftime("%Y-%m-%d %H:%M") if u.created_at else "Recent"
        })

    # 2. Student Profiles & XP (scoped via TenantScope + bounded)
    profiles_db = (
        TenantScope.apply(db.query(StudentProfile), StudentProfile, current_user)
        .options(joinedload(StudentProfile.user), joinedload(StudentProfile.school_class))
        .offset(offset)
        .limit(limit)
        .all()
    )
    student_records = []
    for sp in profiles_db:
        grade = sp.school_class.grade_level if sp.school_class else (sp.grade_level or 10)
        section = sp.school_class.section_name if sp.school_class else "N/A"
        student_records.append({
            "user_id": sp.user_id,
            "name": f"{sp.user.first_name} {sp.user.last_name}" if sp.user else "Student",
            "email": sp.user.email if sp.user else "N/A",
            "grade": grade,
            "section": section,
            "board": sp.board or "CBSE",
            "xp_score": sp.xp_score,
            "streak_count": sp.streak_count,
            "interests": sp.interests or []
        })

    # 3. Content Items & Safety Scores (scoped via TenantScope + bounded)
    content_db = (
        TenantScope.apply(db.query(ContentItem), ContentItem, current_user)
        .order_by(ContentItem.created_at.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )
    content_list = []
    for c in content_db:
        content_list.append({
            "id": c.id,
            "title": c.title,
            "subject": c.subject,
            "topic": c.topic,
            "grade": c.grade_level,
            "board": c.board,
            "type": c.type,
            "safety_score": c.safety_score,
            "edu_score": c.edu_score,
            "views": c.view_count,
            "likes": c.like_count
        })

    # 4. Quiz Attempts (scoped via TenantScope)
    quiz_attempts_db = TenantScope.apply(
        db.query(QuizAttempt), QuizAttempt, current_user
    ).order_by(QuizAttempt.completed_at.desc()).limit(50).all()
    quiz_records = []
    for qa in quiz_attempts_db:
        quiz_records.append({
            "id": qa.id,
            "student_name": f"{qa.student.first_name} {qa.student.last_name}" if qa.student else "Student",
            "score": f"{qa.score}/{qa.max_score}",
            "accuracy": f"{qa.accuracy_percentage:.1f}%",
            "date": qa.completed_at.strftime("%Y-%m-%d %H:%M") if qa.completed_at else "Recent"
        })

    # 5. User Interactions (Recommendation Feedback, scoped via TenantScope)
    interactions_db = TenantScope.apply(
        db.query(UserInteraction), UserInteraction, current_user
    ).order_by(UserInteraction.created_at.desc()).limit(50).all()
    interaction_records = []
    for inter in interactions_db:
        interaction_records.append({
            "id": inter.id,
            "user_email": inter.user.email if inter.user else "User",
            "content_title": inter.content_item.title if inter.content_item else "Lesson",
            "interaction_type": inter.interaction_type,
            "weight": float(inter.weight),
            "dwell_time": f"{inter.dwell_time_seconds}s",
            "created_at": inter.created_at.strftime("%Y-%m-%d %H:%M") if inter.created_at else "Recent"
        })

    # 6. Flashcards (global syllabus items; keep read-only for school admins)
    flashcards_db = db.query(Flashcard).limit(100).all()
    flashcards_list = [{
        "id": f.id,
        "subject": f.subject,
        "topic": f.topic,
        "front": f.front_text,
        "back": f.back_text,
        "hint": f.hint or ""
    } for f in flashcards_db]

    return {
        "stats": {
            "total_users": len(users_list),
            "total_students": len(student_records),
            "total_content_items": len(content_list),
            "total_quiz_attempts": len(quiz_records),
            "total_interactions_logged": len(interaction_records),
            "total_flashcards": len(flashcards_list)
        },
        "users": users_list,
        "students": student_records,
        "content_items": content_list,
        "quiz_attempts": quiz_records,
        "interactions": interaction_records,
        "flashcards": flashcards_list
    }

from fastapi.responses import StreamingResponse
from pydantic import BaseModel, EmailStr
from app.core.excel_exporter import export_database_to_excel_bytes
from app.core.security import get_current_user, RoleChecker
from app.core.redis_client import redis_client
from app.core.email_service import email_service
import secrets

class TeacherInviteRequest(BaseModel):
    email: EmailStr
    first_name: str
    last_name: str
    school_id: Optional[str] = None
    class_ids: Optional[List[str]] = []

class SchoolAdminCreateRequest(BaseModel):
    email: EmailStr
    first_name: str
    last_name: str
    school_id: str

class SchoolCreateRequest(BaseModel):
    name: str
    domain: str
    address: Optional[str] = None

class SchoolClassCreateRequest(BaseModel):
    school_id: Optional[str] = None
    grade_level: int
    section_name: str
    academic_year: str = "2026-2027"

@router.post("/invite-teacher")
def invite_teacher(
    req: TeacherInviteRequest,
    current_user: User = Depends(RoleChecker(["school_admin", "admin"])),
    db: Session = Depends(get_db)
):
    """
    School Admin / Platform Admin endpoint to invite a certified teacher into the tenant boundary.
    Platform admins without a school_id MUST explicitly provide school_id.
    """
    email_clean = normalize_email(str(req.email))
    existing = db.query(User).filter(func.lower(User.email) == email_clean).first()
    if existing:
        raise HTTPException(status_code=400, detail="User with this email already exists.")

    if current_user.role == "school_admin":
        school_id = current_user.school_id
        if not school_id:
            raise HTTPException(status_code=403, detail="School admin account is not assigned to a school tenant.")
    else:
        school_id = req.school_id or current_user.school_id
        if not school_id:
            raise HTTPException(status_code=400, detail="school_id is required when inviting a teacher as platform admin.")
        school_exists = db.query(School).filter(School.id == school_id).first()
        if not school_exists:
            raise HTTPException(status_code=404, detail="Specified school does not exist.")

    if req.class_ids:
        for cid in req.class_ids:
            sc = db.query(SchoolClass).filter(SchoolClass.id == cid).first()
            if not sc or sc.school_id != school_id:
                raise HTTPException(status_code=403, detail=f"Access denied: Class {cid} does not belong to your school tenant.")

    # Create unverified teacher account with random temporary unusable hash
    teacher_user = User(
        email=email_clean,
        password_hash=get_password_hash(secrets.token_urlsafe(32)),
        role="teacher",
        first_name=req.first_name.strip(),
        last_name=req.last_name.strip(),
        is_verified=False, # Must activate via invitation token
        school_id=school_id
    )
    db.add(teacher_user)
    db.flush()

    # Link to classes if specified
    if req.class_ids:
        from app.models.models import teacher_classes
        for cid in req.class_ids:
            db.execute(teacher_classes.insert().values(
                teacher_user_id=teacher_user.id,
                class_id=cid
            ))

    # Generate 7-day invitation token and hash for authoritative DB storage
    invite_token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(invite_token.encode("utf-8")).hexdigest()
    expires_at = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=7)

    invitation = StaffInvitation(
        user_id=teacher_user.id,
        school_id=school_id,
        email=req.email,
        role="teacher",
        token_hash=token_hash,
        status="PENDING",
        expires_at=expires_at,
        created_by=current_user.id
    )
    db.add(invitation)
    db.commit()

    # Cache hashed token in Redis TTL accelerator (never plaintext)
    redis_client.set(f"invite_token_hash:{token_hash}", teacher_user.id, ex=7 * 86400)

    school_obj = db.query(School).filter(School.id == school_id).first()
    school_name = school_obj.name if school_obj else "Partner School"

    email_result = email_service.send_staff_invitation(
        recipient_email=email_clean,
        role="teacher",
        invitation_token=invite_token,
        school_name=school_name
    )

    try:
        AuditLogger.log(
            db=db,
            actor=current_user,
            action="INVITE_TEACHER",
            resource_type="staff_invitation",
            resource_id=invitation.id,
            school_id=school_id,
            status="SUCCESS",
            reason=f"Invited {email_clean}",
        )
    except Exception:
        pass

    return {
        "status": "invitation_dispatched",
        "invitation_id": invitation.id,
        "email": email_clean,
        "role": "teacher",
        "school_id": school_id,
        "delivery": email_result["status"]
    }

@router.post("/create-school-admin")
def create_school_admin(
    req: SchoolAdminCreateRequest,
    current_user: User = Depends(RoleChecker(["admin"])),
    db: Session = Depends(get_db)
):
    """
    Platform Super-Admin endpoint to establish school administrator credentials.
    """
    existing = db.query(User).filter(func.lower(User.email) == normalize_email(str(req.email))).first()
    if existing:
        raise HTTPException(status_code=400, detail="User with this email already exists.")

    school = db.query(School).filter(School.id == req.school_id).first()
    if not school:
        raise HTTPException(status_code=404, detail="School not found.")

    email_clean = normalize_email(str(req.email))
    admin_user = User(
        email=email_clean,
        password_hash=get_password_hash(secrets.token_urlsafe(32)),
        role="school_admin",
        first_name=req.first_name.strip(),
        last_name=req.last_name.strip(),
        is_verified=False,
        school_id=req.school_id
    )
    db.add(admin_user)
    db.flush()

    invite_token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(invite_token.encode("utf-8")).hexdigest()
    expires_at = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=7)

    invitation = StaffInvitation(
        user_id=admin_user.id,
        school_id=req.school_id,
        email=req.email,
        role="school_admin",
        token_hash=token_hash,
        status="PENDING",
        expires_at=expires_at,
        created_by=current_user.id
    )
    db.add(invitation)
    db.commit()

    redis_client.set(f"invite_token_hash:{token_hash}", admin_user.id, ex=7 * 86400)

    email_service.send_staff_invitation(
        recipient_email=req.email,
        role="school_admin",
        invitation_token=invite_token,
        school_name="Edufeedia School Administration"
    )

    return {
        "status": "school_admin_invited",
        "invitation_id": invitation.id,
        "email": req.email,
        "school_id": req.school_id
    }

@router.post("/invitations/{invitation_id}/revoke")
def revoke_staff_invitation(
    invitation_id: str,
    current_user: User = Depends(RoleChecker(["school_admin", "admin"])),
    db: Session = Depends(get_db)
):
    """
    Revoke a pending staff invitation.
    """
    inv = db.query(StaffInvitation).filter(StaffInvitation.id == invitation_id).first()
    if not inv:
        raise HTTPException(status_code=404, detail="Invitation not found.")
    if current_user.role == "school_admin" and inv.school_id != current_user.school_id:
        raise HTTPException(status_code=403, detail="Access denied to this school tenant's invitation.")
    if inv.status != "PENDING":
        raise HTTPException(status_code=400, detail=f"Cannot revoke invitation with status {inv.status}.")
    
    inv.status = "REVOKED"
    inv.revoked_at = datetime.datetime.now(datetime.timezone.utc)
    db.commit()
    return {"status": "revoked", "invitation_id": inv.id}

@router.get("/invitations", response_model=List[Dict[str, Any]])
def list_staff_invitations(
    current_user: User = Depends(RoleChecker(["school_admin", "admin"])),
    db: Session = Depends(get_db)
):
    """Lists staff invitations scoped to the administrator's school tenant."""
    query = db.query(StaffInvitation)
    if current_user.role == "school_admin":
        if not current_user.school_id:
            return []
        query = query.filter(StaffInvitation.school_id == current_user.school_id)
    invs = query.order_by(StaffInvitation.created_at.desc()).limit(100).all()
    return [
        {
            "id": i.id,
            "email": i.email,
            "role": i.role,
            "school_id": i.school_id,
            "status": i.status,
            "expires_at": i.expires_at.isoformat() if i.expires_at else None,
            "created_at": i.created_at.isoformat() if i.created_at else None,
            "accepted_at": i.accepted_at.isoformat() if i.accepted_at else None,
            "revoked_at": i.revoked_at.isoformat() if i.revoked_at else None,
        }
        for i in invs
    ]

@router.get("/schools", response_model=List[Dict[str, Any]])
def list_schools(
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    current_user: User = Depends(RoleChecker(["school_admin", "admin"])),
    db: Session = Depends(get_db)
):
    if current_user.role == "school_admin":
        if not current_user.school_id:
            return []
        schools = db.query(School).filter(School.id == current_user.school_id).all()
    else:
        schools = db.query(School).offset(offset).limit(limit).all()
    return [
        {"id": s.id, "name": s.name, "domain": s.domain, "address": s.address}
        for s in schools
    ]

@router.post("/schools", status_code=status.HTTP_201_CREATED)
def create_school(
    req: SchoolCreateRequest,
    current_user: User = Depends(RoleChecker(["admin"])),
    db: Session = Depends(get_db)
):
    dom = req.domain.strip().lower()
    if db.query(School).filter(func.lower(School.domain) == dom).first():
        raise HTTPException(status_code=409, detail="School domain already exists.")
    school = School(name=req.name.strip(), domain=dom, address=req.address)
    db.add(school)
    db.commit()
    db.refresh(school)
    return {"id": school.id, "name": school.name, "domain": school.domain, "address": school.address}

@router.get("/classes", response_model=List[Dict[str, Any]])
def list_classes(
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    current_user: User = Depends(RoleChecker(["school_admin", "admin"])),
    db: Session = Depends(get_db)
):
    classes = TenantScope.apply(db.query(SchoolClass), SchoolClass, current_user).offset(offset).limit(limit).all()
    return [
        {
            "id": c.id,
            "school_id": c.school_id,
            "grade_level": c.grade_level,
            "section_name": c.section_name,
            "academic_year": c.academic_year,
        }
        for c in classes
    ]

@router.post("/classes", status_code=status.HTTP_201_CREATED)
def create_school_class(
    req: SchoolClassCreateRequest,
    current_user: User = Depends(RoleChecker(["school_admin", "admin"])),
    db: Session = Depends(get_db)
):
    school_id = current_user.school_id if current_user.role == "school_admin" else (req.school_id or current_user.school_id)
    if not school_id:
        raise HTTPException(status_code=400, detail="school_id is required to create a class.")
    if not db.query(School).filter(School.id == school_id).first():
        raise HTTPException(status_code=404, detail="School not found.")
    sc = SchoolClass(
        school_id=school_id,
        grade_level=req.grade_level,
        section_name=req.section_name.strip().upper(),
        academic_year=req.academic_year.strip(),
    )
    db.add(sc)
    db.commit()
    db.refresh(sc)
    return {
        "id": sc.id,
        "school_id": sc.school_id,
        "grade_level": sc.grade_level,
        "section_name": sc.section_name,
        "academic_year": sc.academic_year,
    }

@router.get("/export-excel")
def export_database_records_to_excel(
    current_user: User = Depends(RoleChecker(["school_admin", "admin"])),
    db: Session = Depends(get_db)
):
    """
    Authenticated, tenant-scoped administrative on-demand database report.
    """
    if current_user.role == "school_admin" and not current_user.school_id:
        raise HTTPException(status_code=403, detail="School admin account is not assigned to a school tenant.")
    school_id = current_user.school_id if current_user.role == "school_admin" else None
    excel_stream = export_database_to_excel_bytes(db, school_id=school_id)
    AuditLogger.log(
        db=db,
        actor=current_user,
        action="ADMIN_EXCEL_EXPORTED",
        resource_type="school_export",
        resource_id=school_id or "platform",
        school_id=school_id,
        status="SUCCESS",
        reason="Administrator exported tenant-scoped Excel workbook.",
    )
    return StreamingResponse(
        excel_stream,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="edufeedia_database_records.xlsx"'},
    )

@router.get("/exports/students", response_model=List[Dict[str, Any]])
def export_students_json(
    limit: int = Query(200, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    current_user: User = Depends(RoleChecker(["school_admin", "admin"])),
    db: Session = Depends(get_db)
):
    """
    Export student academic roster strictly scoped to the administrator's school tenant.
    """
    profiles = (
        TenantScope.apply(db.query(StudentProfile), StudentProfile, current_user)
        .options(joinedload(StudentProfile.user), joinedload(StudentProfile.school_class))
        .offset(offset)
        .limit(limit)
        .all()
    )
    AuditLogger.log(
        db=db,
        actor=current_user,
        action="ADMIN_STUDENTS_EXPORTED",
        resource_type="school_export",
        resource_id=current_user.school_id or "platform",
        school_id=current_user.school_id,
        status="SUCCESS",
        reason=f"Exported {len(profiles)} student roster records.",
    )
    return [
        {
            "student_id": sp.user_id,
            "name": f"{sp.user.first_name} {sp.user.last_name}" if sp.user else "Student",
            "email": sp.user.email if sp.user else "N/A",
            "grade_level": sp.school_class.grade_level if sp.school_class else (sp.grade_level or 10),
            "section": sp.school_class.section_name if sp.school_class else "N/A",
            "board": sp.board,
            "xp_score": sp.xp_score,
            "streak_count": sp.streak_count,
            "onboarding_status": sp.onboarding_status,
            "parental_consent_status": sp.parental_consent_status
        }
        for sp in profiles
    ]

@router.get("/exports/learning", response_model=List[Dict[str, Any]])
def export_learning_metrics_json(
    limit: int = Query(200, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    current_user: User = Depends(RoleChecker(["school_admin", "admin"])),
    db: Session = Depends(get_db)
):
    """
    Export aggregate quiz and progress metrics strictly scoped to the administrator's school tenant.
    """
    attempts = (
        TenantScope.apply(db.query(QuizAttempt), QuizAttempt, current_user)
        .options(joinedload(QuizAttempt.student))
        .order_by(QuizAttempt.completed_at.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )
    AuditLogger.log(
        db=db,
        actor=current_user,
        action="ADMIN_LEARNING_EXPORTED",
        resource_type="school_export",
        resource_id=current_user.school_id or "platform",
        school_id=current_user.school_id,
        status="SUCCESS",
        reason=f"Exported {len(attempts)} learning metric records.",
    )
    return [
        {
            "attempt_id": qa.id,
            "student_name": f"{qa.student.first_name} {qa.student.last_name}" if qa.student else "Student",
            "quiz_id": qa.quiz_id,
            "score": qa.score,
            "max_score": qa.max_score,
            "accuracy_percentage": float(qa.accuracy_percentage),
            "completed_at": qa.completed_at.isoformat() if qa.completed_at else None
        }
        for qa in attempts
    ]
