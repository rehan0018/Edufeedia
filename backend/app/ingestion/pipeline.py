from typing import Any, Dict, Optional

from sqlalchemy.orm import Session

from app.ingestion.state_machine import IngestionStage, IngestionStateMachine
from app.models.models import ContentItem, User


class ContentIngestionPipeline:
    """
    End-to-end automated content ingestion, verification, and staging pipeline.
    Delegates to IngestionStateMachine so URLs are fetched (SSRF-safe), extracted,
    safety-audited on their full text, chunked, embedded, and staged for human review.
    Never auto-approves unread content.
    """

    @classmethod
    def ingest_url(
        cls,
        db: Session,
        url: str,
        title: Optional[str] = None,
        description: Optional[str] = None,
        submitted_by_user: Optional[User] = None,
        board: str = "CBSE",
        content_type: str = "video",
        grade_level: int = 10,
        age_min: Optional[int] = None,
        age_max: Optional[int] = None,
        raw_text: Optional[str] = None,
    ) -> Dict[str, Any]:
        sm_res = IngestionStateMachine.run_pipeline(
            db=db,
            url=url,
            title=title,
            description=description,
            raw_text=raw_text,
            submitted_by=submitted_by_user.id if submitted_by_user else None,
            submitted_by_user=submitted_by_user,
            board=board,
            grade_level=grade_level,
            content_type=content_type,
            age_min=age_min,
            age_max=age_max,
        )

        if not sm_res.get("success"):
            return {
                "success": False,
                "status": sm_res.get("error_code", "BLOCKED"),
                "reason": sm_res.get("error_message", "Ingestion rejected."),
                "content_item_id": None,
                "source_id": sm_res.get("source_id"),
                "safety_audit": sm_res.get("safety_audit"),
            }

        content_item_id = sm_res.get("content_item_id")
        item = db.query(ContentItem).filter(ContentItem.id == content_item_id).first() if content_item_id else None

        return {
            "success": True,
            "status": sm_res.get("status", IngestionStage.PENDING_REVIEW),
            "source_id": sm_res.get("source_id"),
            "content_item_id": content_item_id,
            "title": item.title if item else title,
            "subject": item.subject if item else None,
            "topic": item.topic if item else None,
            "grade_level": item.grade_level if item else grade_level,
            "age_min": item.age_min if item else age_min,
            "age_max": item.age_max if item else age_max,
            "safety_score": item.safety_score if item else None,
            "edu_score": item.edu_score if item else None,
            "is_approved": bool(item.is_approved) if item else False,
            "chunks_prepared": sm_res.get("chunks_prepared", 0),
            "safety_audit": sm_res.get("safety_audit"),
        }
