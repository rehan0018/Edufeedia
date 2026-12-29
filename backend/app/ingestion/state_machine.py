import datetime
import hashlib
import logging
from typing import Any, Dict, Optional

from sqlalchemy.orm import Session

from app.embeddings.embedder import embed_content
from app.ingestion.chunker import SemanticChunker
from app.ingestion.extractors.html_extractor import HTMLExtractor
from app.ingestion.extractors.youtube_extractor import YouTubeExtractor
from app.ingestion.metadata_extractor import MetadataExtractor
from app.ingestion.source_verifier import SourceVerifier
from app.models.models import ContentItem, IngestedSource, User
from app.safety.engine import SafetyEngine

logger = logging.getLogger(__name__)


class IngestionStage:
    DISCOVERED = "DISCOVERED"
    FETCHING = "FETCHING"
    EXTRACTED = "EXTRACTED"
    NORMALIZED = "NORMALIZED"
    CURRICULUM_MAPPED = "CURRICULUM_MAPPED"
    SAFETY_CHECKED = "SAFETY_CHECKED"
    CHUNKED = "CHUNKED"
    EMBEDDED = "EMBEDDED"
    PENDING_REVIEW = "PENDING_REVIEW"
    APPROVED = "APPROVED"
    PUBLISHED = "PUBLISHED"
    FAILED = "FAILED"


def _derive_age_bounds(grade_level: int, age_min: Optional[int], age_max: Optional[int]):
    """Derives explicit age bounds from grade level if caller omitted them."""
    if age_min is not None and age_max is not None and age_min <= age_max:
        return age_min, age_max
    base_age = max(5, min(17, grade_level + 5))
    return max(5, base_age - 1), min(18, base_age + 2)


class IngestionStateMachine:
    """
    Observable, recoverable educational content ingestion state machine.
    Fetches target content safely, runs whole-text safety checks, chunks, embeds,
    and ALWAYS stages items as PENDING_REVIEW (never auto-approves unread content).
    """

    PIPELINE_VERSION = "2.1"

    @classmethod
    def run_pipeline(
        cls,
        db: Session,
        url: str,
        title: Optional[str] = None,
        description: Optional[str] = None,
        raw_text: Optional[str] = None,
        submitted_by: Optional[str] = None,
        submitted_by_user: Optional[User] = None,
        board: str = "CBSE",
        grade_level: int = 10,
        content_type: str = "video",
        age_min: Optional[int] = None,
        age_max: Optional[int] = None,
    ) -> Dict[str, Any]:
        url_hash = hashlib.sha256(url.strip().lower().encode("utf-8")).hexdigest()

        source = db.query(IngestedSource).filter(IngestedSource.url_hash == url_hash).first()
        if not source:
            source = IngestedSource(
                source_url=url,
                url_hash=url_hash,
                source_platform="unknown",
                title=title or "Discovered Resource",
                description=description,
                raw_text=raw_text,
                board=board,
                grade_level=grade_level,
                status=IngestionStage.DISCOVERED,
                retry_count=0,
                pipeline_version=cls.PIPELINE_VERSION,
                submitted_by=submitted_by,
            )
            db.add(source)
            db.commit()
            db.refresh(source)

        try:
            # Stage 1: SOURCE VERIFICATION & SSRF GUARD
            cls._transition(db, source, IngestionStage.FETCHING)
            verification = SourceVerifier.verify_url(url)
            if not verification["is_trusted"]:
                return cls._fail(
                    db,
                    source,
                    "UNTRUSTED_DOMAIN",
                    verification.get("reason", "Source domain is not whitelisted for minors."),
                )
            source.source_platform = verification["platform"]

            # Stage 2: EXTRACTION
            cls._transition(db, source, IngestionStage.EXTRACTED)
            extracted_text = raw_text or ""
            extracted_title = title or source.title
            extracted_desc = description or source.description or ""
            fetch_succeeded = bool(raw_text)

            if not extracted_text:
                if "youtube" in (verification.get("platform") or "").lower():
                    yt_meta = YouTubeExtractor.extract_video_metadata(url)
                    if yt_meta.get("success"):
                        extracted_title = title or yt_meta.get("title") or extracted_title
                        extracted_text = yt_meta.get("transcript") or ""
                        fetch_succeeded = bool(extracted_text)
                elif not url.lower().endswith(".pdf"):
                    html_res = HTMLExtractor.fetch_and_extract(url)
                    if html_res.get("success"):
                        extracted_text = html_res.get("extracted_text") or ""
                        fetch_succeeded = bool(extracted_text)

            if not extracted_text:
                extracted_text = f"{extracted_title}. {extracted_desc}".strip()

            source.title = extracted_title
            source.raw_text = extracted_text
            source.description = extracted_desc

            # Stage 3: NORMALIZED
            cls._transition(db, source, IngestionStage.NORMALIZED)
            normalized_text = SemanticChunker.normalize_text(extracted_text)
            source.raw_text = normalized_text

            # Stage 4: CURRICULUM_MAPPED
            cls._transition(db, source, IngestionStage.CURRICULUM_MAPPED)
            meta = MetadataExtractor.extract_metadata(
                title=source.title,
                description=source.description,
                raw_text=normalized_text,
            )
            source.subject = meta["subject"]
            source.topic = meta["topic"]
            source.grade_level = grade_level or meta["estimated_grade"]
            source.curriculum_code = meta.get("curriculum_code")
            source.edu_score = meta["edu_score"]

            resolved_age_min, resolved_age_max = _derive_age_bounds(source.grade_level, age_min, age_max)

            # Stage 5: WHOLE-TEXT SAFETY AUDIT (no 400-char truncation!)
            cls._transition(db, source, IngestionStage.SAFETY_CHECKED)
            full_audit_text = f"{source.title}. {source.description or ''}. {normalized_text}"
            safety_audit = SafetyEngine.audit_content(
                title=source.title,
                description=full_audit_text,
                target_age=resolved_age_min,
            )
            source.safety_audit = safety_audit
            if not safety_audit["is_safe"]:
                return cls._fail(
                    db,
                    source,
                    "SAFETY_VIOLATION",
                    f"Content failed safety filter: {safety_audit['explanation']}",
                    safety_audit=safety_audit,
                )

            # Stage 6: CHUNKED
            cls._transition(db, source, IngestionStage.CHUNKED)
            chunks = SemanticChunker.chunk_text(
                text=normalized_text,
                subject=source.subject,
                topic=source.topic,
                chapter=source.topic,
                default_section="Core Concept & Verified Syllabus",
            )

            # Stage 7: EMBEDDED
            cls._transition(db, source, IngestionStage.EMBEDDED)
            source_embedding = embed_content(
                title=source.title,
                description=source.description or "",
                subject=source.subject,
                topic=source.topic,
                tags=[source.subject, source.topic, source.board],
            )

            # Stage 8: ALWAYS stage as PENDING_REVIEW (human-in-the-loop required before student visibility)
            school_id = (
                submitted_by_user.school_id
                if (submitted_by_user and submitted_by_user.role in ("teacher", "school_admin"))
                else None
            )
            existing_item = db.query(ContentItem).filter(ContentItem.source_url == url).first()
            if not existing_item:
                existing_item = ContentItem(
                    title=source.title,
                    description=source.description,
                    source_url=source.source_url,
                    source_platform=source.source_platform,
                    embed_code=verification.get("embed_code"),
                    type=content_type,
                    board=source.board,
                    grade_level=source.grade_level,
                    age_min=resolved_age_min,
                    age_max=resolved_age_max,
                    subject=source.subject,
                    topic=source.topic,
                    difficulty=meta.get("difficulty", "medium"),
                    duration_minutes=10,
                    safety_score=safety_audit["safety_score"],
                    safety_labels={
                        **safety_audit,
                        "fetch_succeeded": fetch_succeeded,
                    },
                    edu_score=source.edu_score,
                    is_approved=False,
                    human_reviewed=False,
                    moderation_status="PENDING_REVIEW",
                    submitted_by=submitted_by,
                    school_id=school_id,
                    tags=meta.get("detected_keywords", []),
                    embedding=source_embedding,
                )
                db.add(existing_item)
                db.flush()
            else:
                existing_item.safety_score = safety_audit["safety_score"]
                existing_item.safety_labels = {**safety_audit, "fetch_succeeded": fetch_succeeded}
                existing_item.moderation_status = "PENDING_REVIEW"
                existing_item.is_approved = False
                existing_item.human_reviewed = False
                existing_item.age_min = resolved_age_min
                existing_item.age_max = resolved_age_max
                if submitted_by:
                    existing_item.submitted_by = submitted_by

            cls._transition(db, source, IngestionStage.PENDING_REVIEW)
            db.commit()
            return {
                "success": True,
                "status": IngestionStage.PENDING_REVIEW,
                "source_id": source.id,
                "content_item_id": existing_item.id,
                "chunks_prepared": len(chunks),
                "safety_audit": safety_audit,
                "fetch_succeeded": fetch_succeeded,
                "message": "Educational resource fetched, screened, and staged for human review.",
            }

        except Exception as e:
            logger.error("[IngestionStateMachine Crash]: %s", e, exc_info=True)
            return cls._fail(db, source, "INTERNAL_PIPELINE_ERROR", "Ingestion pipeline encountered an internal error.")

    @classmethod
    def _transition(cls, db: Session, source: IngestedSource, new_status: str):
        source.status = new_status
        source.last_attempt_at = datetime.datetime.now(datetime.timezone.utc)
        db.flush()

    @classmethod
    def _fail(
        cls,
        db: Session,
        source: IngestedSource,
        code: str,
        msg: str,
        safety_audit: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        source.status = IngestionStage.FAILED
        source.error_code = code
        source.error_message = msg
        source.retry_count = (source.retry_count or 0) + 1
        source.last_attempt_at = datetime.datetime.now(datetime.timezone.utc)
        db.commit()
        return {
            "success": False,
            "status": IngestionStage.FAILED,
            "error_code": code,
            "error_message": msg,
            "source_id": source.id,
            "safety_audit": safety_audit,
        }
