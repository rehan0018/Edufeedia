from fastapi import APIRouter, Depends, Header, HTTPException, status
from sqlalchemy.orm import Session
import datetime
import hashlib
from typing import Optional, List, Dict, Any

from app.database import get_db
from app.models.models import (
    User, ContentItem, StudentProgress, StudentProfile, SpacedRepetitionSchedule,
    ContentReport, LearningEvent, RewardLedger
)
from app.schemas.schemas import ContentItemOut, ProgressUpdate, ProgressResponse, ContentReportCreate, ContentReportOut
from app.core.security import get_current_user, RoleChecker
from app.core.access_policy import require_learning_access, require_authenticated_user, AccessPolicy
from app.core.age_policy import StudentAgePolicy
from app.core.idempotency import abort_idempotent_operation, begin_idempotent_operation, complete_idempotent_operation
from app.core.rate_limit import make_rate_limit
from app.core.redis_client import redis_client
from app.core.tenant_scope import TenantScope
from app.safety.engine import SafetyEngine
from app.embeddings.embedder import embed_query, embed_content, cosine_similarity

router = APIRouter(prefix="/content", tags=["content"])

_MAX_SEMANTIC_CANDIDATES = 500


def _escape_like(term: str) -> str:
    """Escapes SQL LIKE wildcards so literal %, _, and \\ do not match everything."""
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


@router.get("/explore", dependencies=[Depends(make_rate_limit("content_explore", 90, 60))])
def explore_content(
    query: str = None,
    subject: str = None,
    grade_level: int = None,
    board: str = None,
    content_type: str = None,
    difficulty: str = None,
    limit: int = 50,
    offset: int = 0,
    current_user: User = Depends(require_learning_access),
    db: Session = Depends(get_db)
):
    bounded_limit = min(100, max(1, limit))
    bounded_offset = max(0, offset)
    tenant_key = current_user.school_id or "global"
    filter_sig = hashlib.sha256(
        f"{tenant_key}|{query or ''}|{subject or ''}|{grade_level or ''}|{board or ''}|{content_type or ''}|{difficulty or ''}|{bounded_limit}|{bounded_offset}".encode("utf-8")
    ).hexdigest()[:20]
    cache_key = f"cache:content_explore:{filter_sig}"

    raw_items = redis_client.get_json(cache_key)
    if raw_items is None:
        q = TenantScope.content(db, current_user).filter(ContentItem.is_approved == True)

        if query:
            search = f"%{_escape_like(query)}%"
            q = q.filter(
                (ContentItem.title.ilike(search, escape="\\")) |
                (ContentItem.description.ilike(search, escape="\\")) |
                (ContentItem.topic.ilike(search, escape="\\")) |
                (ContentItem.subject.ilike(search, escape="\\"))
            )
        if subject:
            q = q.filter(ContentItem.subject.ilike(f"%{_escape_like(subject)}%", escape="\\"))
        if grade_level:
            q = q.filter(ContentItem.grade_level == grade_level)
        if board:
            q = q.filter(ContentItem.board == board)
        if content_type:
            q = q.filter(ContentItem.type == content_type)
        if difficulty:
            q = q.filter(ContentItem.difficulty == difficulty)

        items = q.order_by(ContentItem.created_at.desc()).offset(bounded_offset).limit(bounded_limit).all()
        raw_items = [
            {
                "id": item.id,
                "title": item.title,
                "description": item.description,
                "source_url": item.source_url,
                "source_platform": item.source_platform,
                "embed_code": item.embed_code,
                "type": item.type,
                "board": item.board,
                "grade_level": item.grade_level,
                "subject": item.subject,
                "topic": item.topic,
                "difficulty": item.difficulty,
                "duration_minutes": item.duration_minutes,
                "safety_score": item.safety_score,
                "edu_score": item.edu_score,
                "tags": item.tags or [],
            }
            for item in items
        ]
        redis_client.set_json(cache_key, raw_items, ttl_seconds=60)

    # Overlay per-student progress and age-safety policy dynamically
    completed_ids = set()
    target_age = 10
    if current_user.role == "student":
        target_age = StudentAgePolicy.get_student_age(current_user.student_profile)
        completed_logs = db.query(StudentProgress.content_item_id).filter(
            StudentProgress.student_user_id == current_user.id,
            StudentProgress.progress_percentage == 100
        ).all()
        completed_ids = {log[0] for log in completed_logs}

    allowed_policy = StudentAgePolicy.get_allowed_content_policy(target_age)
    min_safety = allowed_policy.get("min_safety_score", 80)

    results = []
    for item in raw_items:
        if current_user.role == "student":
            is_safe = SafetyEngine.is_safe_for_students(
                title=item["title"],
                description=item.get("description") or "",
                tags=item.get("tags"),
                target_age=target_age
            )
            if not is_safe or (item.get("safety_score") is not None and item["safety_score"] < min_safety):
                continue

        results.append({
            "id": item["id"],
            "title": item["title"],
            "description": item["description"],
            "source_url": item["source_url"],
            "source_platform": item["source_platform"],
            "embed_code": item["embed_code"],
            "type": item["type"],
            "board": item["board"],
            "grade_level": item["grade_level"],
            "subject": item["subject"],
            "topic": item["topic"],
            "difficulty": item["difficulty"],
            "duration_minutes": item["duration_minutes"],
            "safety_score": item["safety_score"],
            "edu_score": item["edu_score"],
            "is_completed": item["id"] in completed_ids
        })

    return results

@router.get("/search", dependencies=[Depends(make_rate_limit("content_search", 45, 60))])
def semantic_search_catalog(
    q: str,
    limit: int = 10,
    offset: int = 0,
    current_user: User = Depends(require_learning_access),
    db: Session = Depends(get_db)
):
    """
    Performs bounded 384-dimensional dense vector semantic search over the tenant-scoped catalog.
    Caps database-side candidate loading and supports limit/offset pagination.
    """
    if not q or not q.strip():
        return {"query": q, "total_results": 0, "limit": limit, "offset": offset, "results": []}

    bounded_limit = min(50, max(1, limit))
    bounded_offset = max(0, offset)
    target_age = 10
    if current_user.role == "student":
        target_age = StudentAgePolicy.get_student_age(current_user.student_profile)

    allowed_policy = StudentAgePolicy.get_allowed_content_policy(target_age)
    min_safety = allowed_policy.get("min_safety_score", 80)

    query_vec = embed_query(q.strip())
    base_q = TenantScope.content(db, current_user).filter(ContentItem.is_approved == True)
    if current_user.role == "student":
        base_q = base_q.filter(ContentItem.safety_score >= min_safety)
    # Database-side safety cap prevents loading unbounded catalogs into memory
    approved_items = base_q.order_by(ContentItem.edu_score.desc(), ContentItem.created_at.desc()).limit(_MAX_SEMANTIC_CANDIDATES).all()

    scored_items = []
    for item in approved_items:
        if current_user.role == "student":
            is_safe = SafetyEngine.is_safe_for_students(
                title=item.title,
                description=item.description or "",
                tags=item.tags,
                target_age=target_age
            )
            if not is_safe or (item.safety_score is not None and item.safety_score < min_safety):
                continue

        item_vec = item.embedding
        if not item_vec or len(item_vec) != len(query_vec):
            item_vec = embed_content(item.title, item.description or "", item.subject, item.topic, item.tags)

        sim = cosine_similarity(query_vec, item_vec)
        # Combine semantic cosine similarity with keyword booster
        kw_boost = 0.35 if (q.lower() in item.title.lower() or q.lower() in item.topic.lower() or q.lower() in item.subject.lower()) else 0.0
        final_score = min(1.0, sim + kw_boost)

        if final_score > 0.20: # Semantic relevance threshold
            scored_items.append({
                "id": item.id,
                "title": item.title,
                "description": item.description,
                "subject": item.subject,
                "topic": item.topic,
                "grade_level": item.grade_level,
                "board": item.board,
                "type": item.type,
                "source_url": item.source_url,
                "source_platform": item.source_platform,
                "embed_code": item.embed_code,
                "duration_minutes": item.duration_minutes,
                "safety_score": item.safety_score,
                "edu_score": item.edu_score,
                "semantic_similarity": round(sim, 3),
                "relevance_score": round(final_score, 3),
                "relevance_percentage": int(round(final_score * 100))
            })

    scored_items.sort(key=lambda x: x["relevance_score"], reverse=True)
    results = scored_items[bounded_offset:bounded_offset + bounded_limit]

    return {
        "query": q,
        "total_results": len(scored_items),
        "limit": bounded_limit,
        "offset": bounded_offset,
        "results": results
    }

@router.get("/{content_id}", response_model=ContentItemOut)
def get_content_item(
    content_id: str,
    current_user: User = Depends(require_learning_access),
    db: Session = Depends(get_db)
):
    item = TenantScope.content(db, current_user).filter(ContentItem.id == content_id).first()
    if not item:
        raise HTTPException(status_code=404, detail="Content item not found")
    if not AccessPolicy.can_access_content_item(current_user, item, db):
        raise HTTPException(status_code=404, detail="Content item not found or restricted")
    if current_user.role == "student" and not item.is_approved:
        raise HTTPException(status_code=404, detail="Content item not found or pending administrative approval")
    return item

@router.post("/progress", response_model=ProgressResponse)
def update_progress(
    progress_data: ProgressUpdate,
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    current_user: User = Depends(require_learning_access),
    db: Session = Depends(get_db)
):
    if current_user.role != "student":
        raise HTTPException(status_code=403, detail="Only students can track personal progress")

    idem_cache_key, cached = begin_idempotent_operation("content_progress", current_user.id, idempotency_key)
    if cached is not None:
        return cached

    try:
        # Screen Time & Bedtime Curfew Enforcement Gate
        from app.core.screen_time_enforcer import ScreenTimePolicyEnforcer
        ScreenTimePolicyEnforcer.check_access(db, current_user, action="general")

        item = TenantScope.content(db, current_user).filter(
            ContentItem.id == progress_data.content_item_id,
            ContentItem.is_approved == True
        ).first()
        if not item or not AccessPolicy.can_access_content_item(current_user, item, db):
            raise HTTPException(status_code=404, detail="Content item not found or not approved for students")
    except Exception:
        abort_idempotent_operation(idem_cache_key)
        raise
        
    progress = db.query(StudentProgress).filter(
        StudentProgress.student_user_id == current_user.id,
        StudentProgress.content_item_id == progress_data.content_item_id
    ).first()
    
    xp_earned = 0
    newly_completed = False
    
    # 1. Authoritative Server Learning Event Log
    learning_event = LearningEvent(
        student_user_id=current_user.id,
        content_item_id=item.id,
        event_type="progress_checkpoint" if progress_data.progress_percentage < 100 else "completion_verified",
        progress_percentage=progress_data.progress_percentage,
        verified_seconds=int(progress_data.progress_percentage * (item.duration_minutes or 5) * 0.6)
    )
    db.add(learning_event)
    db.flush()

    if not progress:
        progress = StudentProgress(
            student_user_id=current_user.id,
            content_item_id=progress_data.content_item_id,
            progress_percentage=progress_data.progress_percentage
        )
        if progress_data.progress_percentage == 100:
            progress.completed_at = datetime.datetime.now(datetime.timezone.utc)
            newly_completed = True
        db.add(progress)
    else:
        was_completed = (progress.progress_percentage == 100)
        progress.progress_percentage = max(progress.progress_percentage, progress_data.progress_percentage)
        
        if progress.progress_percentage == 100 and not was_completed:
            progress.completed_at = datetime.datetime.now(datetime.timezone.utc)
            newly_completed = True
            
    # 2. Idempotent XP Disbursement via unique RewardLedger key
    if newly_completed:
        reward_key = f"xp:completion:{current_user.id}:{item.id}"
        existing_reward = db.query(RewardLedger).filter(RewardLedger.unique_reward_key == reward_key).first()
        if not existing_reward:
            reward = RewardLedger(
                student_user_id=current_user.id,
                event_id=learning_event.id,
                reward_type="CONTENT_COMPLETION_XP",
                xp_amount=15,
                unique_reward_key=reward_key
            )
            db.add(reward)
            profile = db.query(StudentProfile).filter(StudentProfile.user_id == current_user.id).first()
            if profile:
                profile.xp_score += 15
                xp_earned = 15
            
        existing_schedule = db.query(SpacedRepetitionSchedule).filter(
            SpacedRepetitionSchedule.student_user_id == current_user.id,
            SpacedRepetitionSchedule.subject == item.subject,
            SpacedRepetitionSchedule.topic == item.topic
        ).first()
        
        if not existing_schedule:
            tomorrow = datetime.date.today() + datetime.timedelta(days=1)
            schedule = SpacedRepetitionSchedule(
                student_user_id=current_user.id,
                subject=item.subject,
                topic=item.topic,
                interval_days=1,
                repetition_number=0,
                easiness_factor=2.50,
                next_review_date=tomorrow
            )
            db.add(schedule)

    try:
        db.commit()
    except Exception:
        db.rollback()
        existing = db.query(StudentProgress).filter(
            StudentProgress.student_user_id == current_user.id,
            StudentProgress.content_item_id == progress_data.content_item_id
        ).first()
        if existing:
            existing.progress_percentage = max(existing.progress_percentage, progress_data.progress_percentage)
            if existing.progress_percentage == 100 and not existing.completed_at:
                existing.completed_at = datetime.datetime.now(datetime.timezone.utc)
            db.commit()
            progress = existing
    
    resp_payload = {
        "status": "success",
        "completed": progress.progress_percentage == 100,
        "xp_earned": xp_earned
    }
    complete_idempotent_operation(idem_cache_key, resp_payload)
    return resp_payload

@router.post("/report", response_model=ContentReportOut)
def report_content(
    report_data: ContentReportCreate,
    current_user: User = Depends(require_authenticated_user),
    db: Session = Depends(get_db)
):
    """
    Submits a content report from student or parent into the moderation queue.
    Closes the feedback loop for unsafe, inaccurate, or developmentally inappropriate material.
    """
    content_item = TenantScope.content(db, current_user).filter(ContentItem.id == report_data.content_item_id).first()
    if not content_item:
        raise HTTPException(status_code=404, detail="Content item not found")

    report = ContentReport(
        reporter_user_id=current_user.id,
        content_item_id=report_data.content_item_id,
        reason=report_data.reason,
        details=report_data.details,
        status="pending_review"
    )
    db.add(report)
    db.commit()
    db.refresh(report)

    return ContentReportOut(
        id=report.id,
        content_item_id=report.content_item_id,
        content_title=content_item.title,
        reporter_id=report.reporter_user_id,
        reason=report.reason,
        details=report.details,
        status=report.status,
        created_at=report.created_at
    )

@router.post("/{content_id}/report", response_model=ContentReportOut)
def report_content_by_id(
    content_id: str,
    reason: str = "Other",
    details: Optional[str] = None,
    current_user: User = Depends(require_authenticated_user),
    db: Session = Depends(get_db)
):
    """
    Direct resource endpoint for reporting a specific content item by path parameter.
    """
    report_data = ContentReportCreate(
        content_item_id=content_id,
        reason=reason if reason in ["Unsafe", "Incorrect", "Not age appropriate", "Not educational", "Broken", "Other"] else "Other",
        details=details
    )
    return report_content(report_data=report_data, current_user=current_user, db=db)
