"""
Multimodal Visual Socratic Solver for EduFeedia.
Disabled by default (VISUAL_SOLVER_ENABLED=false) until a real vision-capable
LLM/OCR provider is configured. When enabled, enforces guardian consent and
the same fail-closed safety gate as the text tutor.
"""

from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.config import settings
from app.core.access_policy import require_ai_access
from app.database import get_db
from app.models.models import User
from app.safety.engine import SafetyEngine
from app.safety.multilingual_safety import MultilingualSafetyEngine

router = APIRouter(prefix="/tutor", tags=["Multimodal Visual Socratic Solver"])


class VisualProblemRequest(BaseModel):
    image_base64: Optional[str] = Field(default=None, max_length=5_000_000)
    image_url: Optional[str] = Field(default=None, max_length=1024)
    subject: str = "Mathematics"
    grade_level: int = Field(default=10, ge=1, le=12)
    student_notes: Optional[str] = Field(default=None, max_length=2000)
    extracted_text_override: Optional[str] = Field(default=None, max_length=2000)


class SocraticVisualStepOut(BaseModel):
    status: str
    problem_extracted: str
    diagram_type: str
    identified_topic: str
    socratic_guidance: str
    first_question: str
    hints: List[str]
    safety_score: float


@router.post("/solve-visual", response_model=SocraticVisualStepOut)
def solve_visual_diagram(
    req: VisualProblemRequest,
    current_user: User = Depends(require_ai_access),
    db: Session = Depends(get_db),
):
    """
    Visual Socratic reasoning endpoint. Strictly gated by VISUAL_SOLVER_ENABLED
    and require_ai_access (guardian consent + onboarding).
    """
    if not settings.VISUAL_SOLVER_ENABLED:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Visual homework solver is disabled until a live vision provider is configured.",
        )

    problem_text = (req.extracted_text_override or req.student_notes or "").strip()
    if not problem_text and not req.image_base64 and not req.image_url:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Please provide an image or problem notes to analyze.",
        )

    if not problem_text:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="OCR/vision extraction is required when no notes are provided.",
        )

    safety_check = MultilingualSafetyEngine.evaluate(problem_text)
    engine_check = SafetyEngine.audit_content(problem_text, target_age=min(17, max(10, req.grade_level + 5)))
    if not safety_check["is_safe"] or not engine_check["is_safe"]:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Safety check failed: Prohibited content detected in submitted problem.",
        )

    from app.ai.llm_client import llm_client
    llm_res = llm_client.generate_socratic_response(
        question=problem_text,
        curriculum_context=f"Visual/diagram problem ({req.subject}, Grade {req.grade_level}): {problem_text}",
        topic=req.subject,
        student_grade=req.grade_level,
        subject=req.subject,
    )

    if not llm_res.get("is_safe", False):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Generated guidance did not pass safety verification.",
        )

    return SocraticVisualStepOut(
        status="success",
        problem_extracted=problem_text,
        diagram_type=f"{req.subject} Problem",
        identified_topic=llm_res.get("topic", req.subject),
        socratic_guidance=llm_res.get("answer", ""),
        first_question=llm_res.get("socratic_cue", ""),
        hints=llm_res.get("follow_up_questions", []),
        safety_score=float(safety_check.get("safety_score", 100.0)),
    )
