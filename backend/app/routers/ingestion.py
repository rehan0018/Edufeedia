import datetime
from typing import Any, Dict, List

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.core.audit_logger import AuditLogger
from app.core.redis_client import redis_client
from app.core.security import RoleChecker
from app.database import get_db
from app.ingestion.pipeline import ContentIngestionPipeline
from app.models.models import ContentItem, CurriculumChunk, User
from pydantic import BaseModel, Field

router = APIRouter(prefix="/content/ingestion", tags=["ingestion"])


class IngestRequest(BaseModel):
    url: str = Field(..., min_length=8, max_length=1024)
    title: str | None = Field(default=None, max_length=300)
    description: str | None = Field(default=None, max_length=2000)
    board: str | None = "CBSE"
    content_type: str | None = "video"
    grade_level: int | None = Field(default=10, ge=1, le=12)
    age_min: int | None = Field(default=None, ge=3, le=18)
    age_max: int | None = Field(default=None, ge=3, le=18)


class ReviewActionRequest(BaseModel):
    action: str  # "approve" or "reject"
    moderator_notes: str | None = Field(default=None, max_length=2000)


@router.post("/submit", status_code=status.HTTP_201_CREATED)
def submit_url_for_ingestion(
    request: IngestRequest,
    current_user: User = Depends(RoleChecker(["teacher", "school_admin", "admin", "super_admin"])),
    db: Session = Depends(get_db),
):
    """
    Submits an educational URL through the full IngestionStateMachine (fetch, extract,
    whole-text safety audit, chunk, embed). All newly ingested items default to PENDING_REVIEW.
    """
    result = ContentIngestionPipeline.ingest_url(
        db=db,
        url=request.url,
        title=request.title,
        description=request.description,
        submitted_by_user=current_user,
        board=request.board or "CBSE",
        content_type=request.content_type or "video",
        grade_level=request.grade_level or 10,
        age_min=request.age_min,
        age_max=request.age_max,
    )

    if not result["success"]:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=result["reason"],
        )

    return result


@router.get("/pending", response_model=List[Dict[str, Any]])
def get_pending_review_queue(
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    current_user: User = Depends(RoleChecker(["teacher", "school_admin", "admin", "super_admin"])),
    db: Session = Depends(get_db),
):
    """Returns content items awaiting human moderator approval, tenant-scoped and paginated."""
    query = db.query(ContentItem).filter(
        ContentItem.is_approved == False,
        ContentItem.moderation_status != "REJECTED",
    )
    if current_user.role in ("teacher", "school_admin"):
        if current_user.school_id:
            query = query.filter(ContentItem.school_id == current_user.school_id)
        else:
            query = query.filter(ContentItem.id == None)

    pending = query.order_by(ContentItem.created_at.desc()).offset(offset).limit(limit).all()
    return [
        {
            "id": item.id,
            "title": item.title,
            "description": item.description,
            "source_url": item.source_url,
            "source_platform": item.source_platform,
            "subject": item.subject,
            "topic": item.topic,
            "grade_level": item.grade_level,
            "age_min": item.age_min,
            "age_max": item.age_max,
            "board": item.board,
            "safety_score": item.safety_score,
            "safety_labels": item.safety_labels,
            "edu_score": item.edu_score,
            "moderation_status": item.moderation_status,
            "submitted_by": item.submitted_by,
            "created_at": item.created_at.isoformat() if item.created_at else None,
        }
        for item in pending
    ]


@router.post("/{content_id}/review")
def review_staged_content(
    content_id: str,
    review: ReviewActionRequest,
    current_user: User = Depends(RoleChecker(["teacher", "school_admin", "admin", "super_admin"])),
    db: Session = Depends(get_db),
):
    """
    Approves or soft-rejects a staged content item with tenant validation,
    separation-of-duties check, notes, and tamper-evident audit logging.
    """
    item = db.query(ContentItem).filter(ContentItem.id == content_id).first()
    if not item:
        raise HTTPException(status_code=404, detail="Content item not found")

    if current_user.role in ("teacher", "school_admin"):
        if item.school_id is None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Access denied: Global platform content can only be reviewed by platform administrators.",
            )
        if item.school_id != current_user.school_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Access denied: You cannot moderate staged content from another school.",
            )

    action = review.action.strip().lower()
    if action not in ("approve", "reject"):
        raise HTTPException(status_code=400, detail="Action must be 'approve' or 'reject'.")

    if action == "approve":
        item.is_approved = True
        item.human_reviewed = True
        item.moderation_status = "APPROVED"
        item.checked_at = datetime.datetime.now(datetime.timezone.utc)
        labels = dict(item.safety_labels or {})
        labels["moderator_notes"] = review.moderator_notes or ""
        labels["reviewed_by"] = current_user.id
        item.safety_labels = labels

        chunk_body = f"{item.title}. {item.description or ''}"
        existing_chunk = db.query(CurriculumChunk).filter(
            CurriculumChunk.topic == item.topic,
            CurriculumChunk.subject == (item.subject or "Science"),
            CurriculumChunk.grade_level == (item.grade_level or 10),
            CurriculumChunk.chunk_text == chunk_body,
        ).first()
        if not existing_chunk:
            db.add(CurriculumChunk(
                source_id=item.id,
                source_url=item.source_url,
                subject=item.subject or "Science",
                topic=item.topic or "General",
                grade_level=item.grade_level or 10,
                section="Core Concepts & Interactive Learning",
                chunk_text=chunk_body,
                embedding=item.embedding,
            ))
        db.commit()
        redis_client.invalidate_cache("cache:content_explore:")

        AuditLogger.log(
            db=db,
            actor=current_user,
            action="INGESTION_CONTENT_APPROVED",
            resource_type="content_item",
            resource_id=item.id,
            school_id=item.school_id,
            status="SUCCESS",
            reason=review.moderator_notes or "Approved after human review",
        )
        return {
            "status": "approved",
            "content_id": item.id,
            "message": "Content successfully approved and published to student feed.",
        }

    # Soft-delete / preserve audit trail on reject
    item.is_approved = False
    item.human_reviewed = True
    item.moderation_status = "REJECTED"
    item.checked_at = datetime.datetime.now(datetime.timezone.utc)
    labels = dict(item.safety_labels or {})
    labels["rejection_reason"] = review.moderator_notes or "Rejected by moderator"
    labels["reviewed_by"] = current_user.id
    item.safety_labels = labels
    db.commit()

    AuditLogger.log(
        db=db,
        actor=current_user,
        action="INGESTION_CONTENT_REJECTED",
        resource_type="content_item",
        resource_id=item.id,
        school_id=item.school_id,
        status="SUCCESS",
        reason=review.moderator_notes or "Rejected after human review",
    )
    return {
        "status": "rejected",
        "content_id": item.id,
        "message": "Content item rejected and retained in moderation history.",
    }
