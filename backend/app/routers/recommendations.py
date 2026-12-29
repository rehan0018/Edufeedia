from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from typing import Dict, Any

from app.database import get_db
from app.models.models import User, StudentProfile, ContentItem
from app.schemas.schemas import (
    RecommendationFeedOut, InteractionCreate, InteractionOut,
    SafetyCheckRequest, SafetyReportOut
)
from app.core.security import RoleChecker
from app.core.tenant_scope import TenantScope
from app.core.age_policy import StudentAgePolicy, ProcessingPurpose
from app.core.consent_service import ConsentService
from app.safety.engine import SafetyEngine
from app.learning.feedback import log_interaction
from app.recommender.hybrid import recommender_instance

router = APIRouter(prefix="/recommendations", tags=["recommendations"])

@router.get("/feed", response_model=RecommendationFeedOut)
def get_personalized_feed(
    current_user: User = Depends(RoleChecker(["student"])),
    db: Session = Depends(get_db)
):
    """
    Returns the multi-stage personalized recommendation feed with explainability scores.
    Falls back gracefully to static un-profiled curriculum feed if personalization consent is revoked.
    """
    has_personalization_consent = ConsentService.has_valid_consent(
        db=db,
        student_user=current_user,
        purpose=ProcessingPurpose.PERSONALIZED_RECOMMENDATIONS
    )

    feed = recommender_instance.get_personalized_recommendations(
        db=db,
        student_id=current_user.id,
        limit=4
    )
    if not has_personalization_consent:
        # Strip personalized explanation metadata to guarantee zero behavioral profiling
        for item in feed.get("items", []):
            if isinstance(item, dict):
                item["relevance_percentage"] = 50
                if isinstance(item.get("explanation"), dict):
                    item["explanation"]["candidate_source"] = "standard_curriculum_catalog"
                    item["explanation"]["behavioral_score"] = 0.0
                    item["explanation"]["interest_match"] = 0.0
        for item in feed.get("recommendations", []):
            item["source"] = "standard_curriculum_catalog"
            item["score"] = 0.50
            item["explanation_reason"] = "Standard curriculum topic based on your current enrolled grade syllabus."
    return feed

@router.post("/interaction", response_model=InteractionOut, status_code=status.HTTP_201_CREATED)
def record_interaction(
    interaction_in: InteractionCreate,
    current_user: User = Depends(RoleChecker(["student"])),
    db: Session = Depends(get_db)
):
    """
    Records an implicit interaction (view, click, like, bookmark, dwell time, skip) to train collaborative feedback.
    """
    item = TenantScope.content(db, current_user).filter(
        ContentItem.id == interaction_in.content_item_id,
        ContentItem.is_approved == True
    ).first()
    if not item:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Content item not found or not approved for student interaction"
        )

    interaction = log_interaction(
        db=db,
        user_id=current_user.id,
        content_item_id=interaction_in.content_item_id,
        interaction_type=interaction_in.interaction_type,
        dwell_time_seconds=interaction_in.dwell_time_seconds or 0
    )

    return interaction

@router.post("/inspect-safety", response_model=SafetyReportOut)
def inspect_content_safety(
    request: SafetyCheckRequest,
    current_user: User = Depends(RoleChecker(["student", "teacher", "parent", "school_admin"])),
    db: Session = Depends(get_db)
):
    """
    Evaluates arbitrary content against the Safety Engine.
    For students, derives target age authoritatively from StudentProfile.
    """
    target_age = request.target_age_group or 15
    if current_user.role == "student":
        target_age = StudentAgePolicy.get_student_age(current_user.student_profile)

    audit = SafetyEngine.audit_content(
        title=request.title,
        description=request.description or "",
        target_age=target_age
    )
    return audit
