"""
Human Moderation Workflow Router for EduFeedia.
Supports educators, school admins, and trust & safety moderators in reviewing
suspicious content, OCR snippets, and flagged video keyframes before publication.
"""

import datetime
import statistics
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.audit_logger import AuditLogger
from app.core.redis_client import redis_client
from app.core.security import RoleChecker
from app.database import get_db
from app.models.models import ContentItem, ContentModerationItem, User

router = APIRouter(prefix="/moderation", tags=["Trust & Safety Moderation"])

_ACTION_TO_STATUS = {
    "APPROVE": "APPROVED",
    "REJECT": "REJECTED",
    "QUARANTINE": "QUARANTINED",
    "REQUEST_CHANGES": "REQUESTED_CHANGES",
}


class ModerationActionRequest(BaseModel):
    action: str = Field(..., pattern="^(APPROVE|REJECT|QUARANTINE|REQUEST_CHANGES)$")
    notes: Optional[str] = Field(default=None, max_length=2000)


class MultimodalScanRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=300)
    content_type: str = "video"
    duration_seconds: Optional[int] = Field(default=300, ge=0, le=36000)
    sampled_frames: Optional[List[Dict[str, Any]]] = None
    timestamped_transcript: Optional[List[Dict[str, Any]]] = None
    ocr_text: Optional[str] = Field(default=None, max_length=10000)
    visual_tags: Optional[List[str]] = None


@router.get("/queue", response_model=List[Dict[str, Any]])
def get_moderation_queue(
    status_filter: Optional[str] = Query("PENDING", description="Filter by status: PENDING, APPROVED, REJECTED, QUARANTINED, ALL"),
    risk_filter: Optional[str] = Query(None, description="Filter by risk: low, medium, high, critical"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    current_user: User = Depends(RoleChecker(["teacher", "school_admin", "admin", "super_admin"])),
    db: Session = Depends(get_db),
):
    query = db.query(ContentModerationItem)
    if status_filter and status_filter.upper() != "ALL":
        query = query.filter(ContentModerationItem.status == status_filter.upper())
    if risk_filter:
        query = query.filter(ContentModerationItem.risk_level == risk_filter.lower())

    items = query.order_by(ContentModerationItem.created_at.desc()).offset(offset).limit(limit).all()

    return [
        {
            "id": item.id,
            "content_item_id": item.content_item_id,
            "title": item.title,
            "source_url": item.source_url,
            "source_platform": item.source_platform,
            "risk_level": item.risk_level,
            "ai_safety_score": float(item.ai_safety_score or 0.0),
            "flagged_reasons": item.flagged_reasons or [],
            "extracted_text_snippet": item.extracted_text_snippet,
            "multimodal_evidence": item.multimodal_evidence,
            "status": item.status,
            "moderator_notes": item.moderator_notes,
            "action_timestamp": item.action_timestamp.isoformat() if item.action_timestamp else None,
            "created_at": item.created_at.isoformat() if item.created_at else None,
        }
        for item in items
    ]


@router.post("/{item_id}/action", response_model=Dict[str, Any])
def take_moderation_action(
    item_id: str,
    action_in: ModerationActionRequest,
    current_user: User = Depends(RoleChecker(["teacher", "school_admin", "admin", "super_admin"])),
    db: Session = Depends(get_db),
):
    mod_item = db.query(ContentModerationItem).filter(ContentModerationItem.id == item_id).first()
    if not mod_item:
        raise HTTPException(status_code=404, detail="Moderation queue item not found.")

    normalized_status = _ACTION_TO_STATUS.get(action_in.action, action_in.action)
    mod_item.status = normalized_status
    mod_item.moderator_user_id = current_user.id
    mod_item.moderator_notes = action_in.notes
    mod_item.action_timestamp = datetime.datetime.now(datetime.timezone.utc)

    if mod_item.content_item_id:
        c_item = db.query(ContentItem).filter(ContentItem.id == mod_item.content_item_id).first()
        if c_item:
            if action_in.action == "APPROVE":
                c_item.is_approved = True
                c_item.human_reviewed = True
                c_item.moderation_status = "APPROVED"
            elif action_in.action in ("REJECT", "QUARANTINE"):
                c_item.is_approved = False
                c_item.human_reviewed = True
                c_item.moderation_status = normalized_status

    db.commit()
    db.refresh(mod_item)
    redis_client.invalidate_cache("cache:content_explore:")

    AuditLogger.log(
        db=db,
        actor=current_user,
        action="CONTENT_MODERATION_DECISION",
        resource_type="content_moderation_item",
        resource_id=item_id,
        status="SUCCESS",
        reason=f"Action: {action_in.action}. Notes: {action_in.notes or 'None'}",
    )

    return {
        "status": "success",
        "message": f"Moderation decision '{action_in.action}' applied to item '{mod_item.title}'.",
        "item_id": item_id,
        "moderator": current_user.email,
        "action_taken": action_in.action,
        "item_status": normalized_status,
        "updated_at": mod_item.action_timestamp.isoformat(),
    }


@router.get("/stats", response_model=Dict[str, Any])
def get_moderation_stats(
    current_user: User = Depends(RoleChecker(["teacher", "school_admin", "admin", "super_admin"])),
    db: Session = Depends(get_db),
):
    """Returns real trust & safety moderation throughput, backlog, and turnaround metrics."""
    pending = db.query(ContentModerationItem).filter(ContentModerationItem.status == "PENDING").count()
    approved = db.query(ContentModerationItem).filter(
        ContentModerationItem.status.in_(("APPROVED", "APPROVE"))
    ).count()
    rejected = db.query(ContentModerationItem).filter(
        ContentModerationItem.status.in_(("REJECTED", "REJECT"))
    ).count()
    quarantined = db.query(ContentModerationItem).filter(
        ContentModerationItem.status.in_(("QUARANTINED", "QUARANTINE"))
    ).count()

    # Compute real median turnaround hours from reviewed items
    reviewed = db.query(ContentModerationItem).filter(
        ContentModerationItem.action_timestamp.isnot(None),
        ContentModerationItem.created_at.isnot(None),
    ).limit(200).all()
    durations = []
    for r in reviewed:
        created = r.created_at if r.created_at.tzinfo else r.created_at.replace(tzinfo=datetime.timezone.utc)
        acted = r.action_timestamp if r.action_timestamp.tzinfo else r.action_timestamp.replace(tzinfo=datetime.timezone.utc)
        diff_hours = max(0.0, (acted - created).total_seconds() / 3600.0)
        durations.append(diff_hours)

    median_hours = round(statistics.median(durations), 2) if durations else None

    return {
        "pending_reviews": pending,
        "approved_count": approved,
        "rejected_count": rejected,
        "quarantined_count": quarantined,
        "total_processed": approved + rejected + quarantined,
        "median_turnaround_hours": median_hours,
        "fail_closed_enforced": True,
    }


@router.post("/scan-pipeline", response_model=Dict[str, Any])
def run_multimodal_safety_scan(
    scan_req: MultimodalScanRequest,
    current_user: User = Depends(RoleChecker(["teacher", "school_admin", "admin", "super_admin"])),
    db: Session = Depends(get_db),
):
    """
    Staff-only automated multimodal safety analysis. Suspicious items are queued for human review.
    """
    from app.safety.multimodal_safety import MultimodalSafetyPipeline

    if scan_req.content_type == "video":
        scan_res = MultimodalSafetyPipeline.scan_video_with_frame_sampling(
            video_title=scan_req.title,
            duration_seconds=scan_req.duration_seconds or 300,
            sampled_frames=scan_req.sampled_frames,
            timestamped_transcript=scan_req.timestamped_transcript,
        )
    else:
        scan_res = MultimodalSafetyPipeline.scan_image(
            extracted_ocr_text=scan_req.ocr_text,
            visual_tags=scan_req.visual_tags,
        )

    queued_item_id = None
    if not scan_res.get("is_safe", True) or scan_res.get("moderation_status") == "SUSPICIOUS":
        flagged = []
        if "frame_violations" in scan_res:
            flagged.extend([f"Unsafe frame at {fv['timestamp']}" for fv in scan_res["frame_violations"]])
        if "transcript_violations" in scan_res:
            flagged.extend([f"Violating transcript at {tv['timestamp']}" for tv in scan_res["transcript_violations"]])
        if not flagged and not scan_res.get("is_safe"):
            flagged.append("OCR/Visual prohibited content detected")

        mod_item = ContentModerationItem(
            title=scan_req.title,
            source_url="https://edufeedia.org/staged-media",
            source_platform="Ingestion Pipeline",
            risk_level="high" if scan_res.get("overall_safety_score", 50) < 40 else "medium",
            ai_safety_score=scan_res.get("overall_safety_score", 50.0),
            flagged_reasons=flagged,
            multimodal_evidence=scan_res,
            status="PENDING",
        )
        db.add(mod_item)
        db.commit()
        db.refresh(mod_item)
        queued_item_id = mod_item.id

    return {
        "status": "completed",
        "scan_results": scan_res,
        "routed_to_human_queue": queued_item_id is not None,
        "moderation_queue_item_id": queued_item_id,
    }
