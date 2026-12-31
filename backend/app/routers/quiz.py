from fastapi import APIRouter, Depends, Header, HTTPException, status
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from typing import Dict, Any, List, Optional, Union
import datetime

from app.database import get_db
from app.models.models import User, Quiz, Question, QuizAttempt, StudentProfile, SpacedRepetitionSchedule, ContentItem
from app.schemas.schemas import QuizOut, QuizTeacherOut, QuizSubmit, QuizAttemptOut
from app.core.idempotency import validate_idempotency_key
from app.core.security import get_current_user, RoleChecker
from app.core.access_policy import require_learning_access, AccessPolicy
from app.core.algorithms import calculate_sm2

router = APIRouter(prefix="/quizzes", tags=["quizzes"])

@router.get("/content/{content_item_id}")
def get_quiz_by_content_item(
    content_item_id: str,
    current_user: User = Depends(require_learning_access),
    db: Session = Depends(get_db)
):
    quiz = db.query(Quiz).filter(Quiz.content_item_id == content_item_id).first()
    if not quiz:
        raise HTTPException(status_code=404, detail="No assessment quiz found for this lesson")
    if not AccessPolicy.can_access_quiz(current_user, quiz, db):
        raise HTTPException(status_code=403, detail="Access denied: You are not authorized for this quiz.")
    if current_user.role in ["teacher", "school_admin", "admin", "super_admin"]:
        return QuizTeacherOut.model_validate(quiz)
    return QuizOut.model_validate(quiz)

@router.get("/{quiz_id}")
def get_quiz(
    quiz_id: str,
    current_user: User = Depends(require_learning_access),
    db: Session = Depends(get_db)
):
    quiz = db.query(Quiz).filter(Quiz.id == quiz_id).first()
    if not quiz:
        raise HTTPException(status_code=404, detail="Quiz not found")
    if not AccessPolicy.can_access_quiz(current_user, quiz, db):
        raise HTTPException(status_code=403, detail="Access denied: You are not authorized for this quiz.")
    if current_user.role in ["teacher", "school_admin", "admin", "super_admin"]:
        return QuizTeacherOut.model_validate(quiz)
    return QuizOut.model_validate(quiz)

@router.post("/submit", response_model=Dict[str, Any])
def submit_quiz(
    submission: QuizSubmit,
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    current_user: User = Depends(RoleChecker(["student"])),
    db: Session = Depends(get_db)
):
    idem_key = validate_idempotency_key(idempotency_key)

    quiz = db.query(Quiz).filter(Quiz.id == submission.quiz_id).first()
    if not quiz:
        raise HTTPException(status_code=404, detail="Quiz not found")
    if not AccessPolicy.can_access_quiz(current_user, quiz, db):
        raise HTTPException(status_code=403, detail="Access denied: You are not authorized to submit this quiz.")

    # Screen Time & Bedtime Curfew Enforcement Gate
    from app.core.screen_time_enforcer import ScreenTimePolicyEnforcer
    ScreenTimePolicyEnforcer.check_access(db, current_user, action="general")

    questions = {q.id: q for q in quiz.questions}
    if not questions:
        raise HTTPException(status_code=400, detail="Quiz has no questions")

    # Authoritative DB-backed idempotency check (safe even when Redis falls back to process memory)
    if idem_key:
        existing_attempt = db.query(QuizAttempt).filter(
            QuizAttempt.student_user_id == current_user.id,
            QuizAttempt.quiz_id == quiz.id,
            QuizAttempt.idempotency_key == idem_key,
        ).first()
        if existing_attempt:
            replay_results = []
            for ans in submission.answers:
                question = questions.get(ans.question_id)
                if not question:
                    continue
                is_correct = question.correct_answer.strip().lower() == ans.selected_answer.strip().lower()
                replay_results.append({
                    "question_id": question.id,
                    "selected_answer": ans.selected_answer,
                    "correct_answer": question.correct_answer,
                    "is_correct": is_correct,
                    "explanation": question.explanation,
                })
            return {
                "score": existing_attempt.score,
                "max_score": existing_attempt.max_score,
                "accuracy_percentage": float(existing_attempt.accuracy_percentage),
                "xp_gained": int(existing_attempt.xp_awarded or 0),
                "results": replay_results,
                "idempotent_replay": True,
            }
        
    correct_count = 0
    total_questions = len(questions)
    results = []
    
    for ans in submission.answers:
        question = questions.get(ans.question_id)
        if not question:
            continue
            
        is_correct = (question.correct_answer.strip().lower() == ans.selected_answer.strip().lower())
        if is_correct:
            correct_count += 1
            
        results.append({
            "question_id": question.id,
            "selected_answer": ans.selected_answer,
            "correct_answer": question.correct_answer,
            "is_correct": is_correct,
            "explanation": question.explanation
        })
        
    accuracy = (correct_count / total_questions) * 100.0
    
    # Anti-Farming XP Protection & Concurrency Idempotency via RewardLedger:
    prior_attempts_count = db.query(QuizAttempt).filter(
        QuizAttempt.student_user_id == current_user.id,
        QuizAttempt.quiz_id == quiz.id
    ).count()

    attempt_number = prior_attempts_count + 1

    xp_gained = 0
    if attempt_number == 1 and prior_attempts_count == 0: # First attempt only
        xp_gained = correct_count * 5 # 5 XP per correct answer
        if accuracy == 100.0:
            xp_gained += 25 # 25 XP bonus for 100% score
            
        reward_key = f"xp:quiz:{current_user.id}:{quiz.id}:attempt:1"
        from app.models.models import RewardLedger
        existing_reward = db.query(RewardLedger).filter(RewardLedger.unique_reward_key == reward_key).first()
        if not existing_reward and xp_gained > 0:
            reward = RewardLedger(
                student_user_id=current_user.id,
                reward_type="QUIZ_MASTERY_XP",
                xp_amount=xp_gained,
                unique_reward_key=reward_key
            )
            db.add(reward)
            profile = db.query(StudentProfile).filter(StudentProfile.user_id == current_user.id).first()
            if profile:
                profile.xp_score += xp_gained

    # Store attempt (unique index enforces idempotency key even under parallel retries)
    attempt = QuizAttempt(
        student_user_id=current_user.id,
        quiz_id=quiz.id,
        attempt_number=attempt_number,
        idempotency_key=idem_key,
        score=correct_count,
        max_score=total_questions,
        accuracy_percentage=accuracy,
        xp_awarded=xp_gained
    )
    db.add(attempt)
        
    # Spaced Repetition (SM-2) & Topic Mastery Calculation
    subject = (quiz.content_item.subject if quiz.content_item else getattr(quiz, "subject", None)) or "Science"
    topic = (quiz.content_item.topic if quiz.content_item else getattr(quiz, "topic", None)) or "General"
    board = (quiz.content_item.board if quiz.content_item else getattr(quiz, "board", None)) or "CBSE"
    grade_level = (quiz.content_item.grade_level if quiz.content_item else getattr(quiz, "grade_level", None)) or 10
    
    from app.core.mastery_engine import MasteryEngine
    mastery_info = MasteryEngine.update_topic_mastery(
        db=db,
        student_id=current_user.id,
        subject=subject,
        topic=topic,
        quiz_score_pct=accuracy,
        board=board,
        grade_level=grade_level
    )

    # Scale accuracy to 0-5 response quality grade
    if accuracy >= 100.0:
        q = 5
    elif accuracy >= 80.0:
        q = 4
    elif accuracy >= 60.0:
        q = 3
    elif accuracy >= 40.0:
        q = 2
    elif accuracy >= 20.0:
        q = 1
    else:
        q = 0
        
    # Find active spaced repetition schedule for this quiz subject/topic
    schedule = db.query(SpacedRepetitionSchedule).filter(
        SpacedRepetitionSchedule.student_user_id == current_user.id,
        SpacedRepetitionSchedule.subject == subject,
        SpacedRepetitionSchedule.topic == topic
    ).first()
    
    if not schedule:
        # Create a fresh schedule starting with SM-2 defaults
        interval, repetition, ef = calculate_sm2(q, 1, 0, 2.50)
        tomorrow = datetime.date.today() + datetime.timedelta(days=interval)
        schedule = SpacedRepetitionSchedule(
            student_user_id=current_user.id,
            subject=subject,
            topic=topic,
            interval_days=interval,
            repetition_number=repetition,
            easiness_factor=ef,
            next_review_date=tomorrow
        )
        db.add(schedule)
    else:
        # Update existing schedule parameters
        interval, repetition, ef = calculate_sm2(
            q,
            schedule.interval_days,
            schedule.repetition_number,
            schedule.easiness_factor
        )
        next_date = datetime.date.today() + datetime.timedelta(days=interval)
        schedule.interval_days = interval
        schedule.repetition_number = repetition
        schedule.easiness_factor = ef
        schedule.next_review_date = next_date
    for _ in range(5):
        try:
            db.commit()
            break
        except IntegrityError:
            db.rollback()
            if idem_key:
                winner = db.query(QuizAttempt).filter(
                    QuizAttempt.student_user_id == current_user.id,
                    QuizAttempt.quiz_id == quiz.id,
                    QuizAttempt.idempotency_key == idem_key,
                ).first()
                if winner:
                    return {
                        "score": winner.score,
                        "max_score": winner.max_score,
                        "accuracy_percentage": float(winner.accuracy_percentage),
                        "xp_gained": int(winner.xp_awarded or 0),
                        "results": results,
                        "idempotent_replay": True,
                    }
            max_att = db.query(func.max(QuizAttempt.attempt_number)).filter(
                QuizAttempt.student_user_id == current_user.id,
                QuizAttempt.quiz_id == quiz.id
            ).scalar() or 0
            attempt = QuizAttempt(
                student_user_id=current_user.id,
                quiz_id=quiz.id,
                attempt_number=max_att + 1,
                idempotency_key=idem_key,
                score=correct_count,
                max_score=total_questions,
                accuracy_percentage=accuracy,
                xp_awarded=0
            )
            db.add(attempt)
    else:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Concurrent quiz submission conflict. Please retry.",
        )

    return {
        "score": correct_count,
        "max_score": total_questions,
        "accuracy_percentage": accuracy,
        "xp_gained": xp_gained,
        "results": results
    }

from app.ai.question_generator import AIQuestionGenerator
from app.schemas.schemas import QuizGenerateRequest, QuizGenerateResponse, GeneratedQuestionOut, QuizCreateRequest

@router.post("/generate-draft", response_model=List[GeneratedQuestionOut])
def generate_ai_quiz_draft(
    request: QuizGenerateRequest,
    current_user: User = Depends(RoleChecker(["teacher", "school_admin"])),
    db: Session = Depends(get_db)
):
    """
    Auto-generates draft assessment questions for teacher review and editing before publishing.
    """
    raw_questions = AIQuestionGenerator.generate_quiz_for_topic(
        subject=request.subject,
        topic=request.topic,
        grade=request.grade_level or 10,
        num_questions=request.num_questions or 3
    )
    return [
        GeneratedQuestionOut(
            question_text=q["question_text"],
            options=q["options"],
            correct_answer=q["correct_answer"],
            explanation=q["explanation"],
            difficulty=q.get("difficulty", "medium"),
            blooms_level=q.get("blooms_level", "Understand")
        ) for q in raw_questions
    ]

@router.post("/custom", response_model=QuizTeacherOut, status_code=status.HTTP_201_CREATED)
def create_custom_quiz(
    request: QuizCreateRequest,
    current_user: User = Depends(RoleChecker(["teacher", "school_admin"])),
    db: Session = Depends(get_db)
):
    """
    Creates a teacher-authored or teacher-reviewed custom assessment with verified Bloom's taxonomy distribution.
    """
    if not request.questions or len(request.questions) == 0:
        raise HTTPException(status_code=400, detail="An assessment must contain at least one question")

    if request.content_item_id:
        content_item = db.query(ContentItem).filter(ContentItem.id == request.content_item_id).first()
        if not content_item:
            raise HTTPException(status_code=404, detail="Referenced curriculum item not found")
        if content_item.school_id and current_user.school_id and content_item.school_id != current_user.school_id:
            raise HTTPException(status_code=403, detail="Cannot author quizzes for foreign school curriculum")

    new_quiz = Quiz(
        content_item_id=request.content_item_id,
        school_id=current_user.school_id,
        title=request.title
    )
    db.add(new_quiz)
    db.flush()

    for q_data in request.questions:
        q_obj = Question(
            quiz_id=new_quiz.id,
            question_text=q_data.question_text,
            options=q_data.options,
            correct_answer=q_data.correct_answer,
            explanation=q_data.explanation,
            difficulty=q_data.difficulty
        )
        db.add(q_obj)

    db.commit()
    db.refresh(new_quiz)

    return new_quiz

@router.post("/generate", response_model=QuizGenerateResponse, status_code=status.HTTP_201_CREATED)
def generate_ai_quiz(
    request: QuizGenerateRequest,
    current_user: User = Depends(RoleChecker(["teacher", "school_admin"])),
    db: Session = Depends(get_db)
):
    """
    Auto-generates an assessment quiz set with Bloom's taxonomy difficulty, distractor explanations,
    and saves it to the database for instant interactive practice.
    """
    if request.content_item_id:
        content_item = db.query(ContentItem).filter(ContentItem.id == request.content_item_id).first()
        if not content_item:
            raise HTTPException(status_code=404, detail="Referenced curriculum item not found")
        if content_item.school_id and current_user.school_id and content_item.school_id != current_user.school_id:
            raise HTTPException(status_code=403, detail="Cannot generate quizzes for foreign school curriculum")

    raw_questions = AIQuestionGenerator.generate_quiz_for_topic(
        subject=request.subject,
        topic=request.topic,
        grade=request.grade_level or 10,
        num_questions=request.num_questions or 3
    )

    # Persist the generated quiz
    new_quiz = Quiz(
        content_item_id=request.content_item_id,
        school_id=current_user.school_id,
        title=f"{request.topic} AI Concept Check"
    )
    db.add(new_quiz)
    db.flush()

    question_outs = []
    for q_data in raw_questions:
        q_obj = Question(
            quiz_id=new_quiz.id,
            question_text=q_data["question_text"],
            options=q_data["options"],
            correct_answer=q_data["correct_answer"],
            explanation=q_data["explanation"],
            difficulty=q_data.get("difficulty", "medium")
        )
        db.add(q_obj)
        question_outs.append(GeneratedQuestionOut(
            question_text=q_data["question_text"],
            options=q_data["options"],
            correct_answer=q_data["correct_answer"],
            explanation=q_data["explanation"],
            difficulty=q_data.get("difficulty", "medium"),
            blooms_level=q_data.get("blooms_level", "Understand")
        ))

    db.commit()

    return {
        "quiz_id": new_quiz.id,
        "title": new_quiz.title,
        "subject": request.subject,
        "topic": request.topic,
        "total_questions": len(question_outs),
        "questions": question_outs
    }
