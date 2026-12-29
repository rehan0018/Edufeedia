"""Regression test for DB-5 / HP4: DB-backed Idempotency-Key unique constraint on QuizAttempt."""

from concurrent.futures import ThreadPoolExecutor
import datetime
import os
import sys
import uuid

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
os.environ["ENVIRONMENT"] = "test"

from app.database import Base
from app.models.models import Question, Quiz, QuizAttempt, School, StudentProfile, User
from app.routers.quiz import submit_quiz
from app.schemas.schemas import QuizSubmit


def test_duplicate_quiz_submit_with_same_idempotency_key_creates_one_attempt(tmp_path):
    db_file = tmp_path / "quiz_idemp.db"
    eng = create_engine(
        f"sqlite:///{db_file.as_posix()}",
        connect_args={"check_same_thread": False, "timeout": 30},
    )
    Base.metadata.create_all(bind=eng)
    Session = sessionmaker(autocommit=False, autoflush=False, bind=eng)

    with Session() as db:
        school = School(name="Apex", domain="apex-quiz.edu")
        db.add(school)
        db.flush()
        stu = User(
            email="stu@apex-quiz.edu", role="student",
            first_name="S", last_name="One", school_id=school.id, account_status="ACTIVE",
        )
        db.add(stu)
        db.flush()
        db.add(StudentProfile(
            user_id=stu.id, school_id=school.id, grade_level=10, board="CBSE",
            date_of_birth=datetime.date(2002, 1, 1),  # adult student exempt from guardian consent check
            onboarding_status="COMPLETED", parental_consent_status="EXEMPT_ADULT",
            learning_access_status="ACTIVE",
        ))
        quiz = Quiz(title="Newton Quiz", school_id=school.id)
        db.add(quiz)
        db.flush()
        q1 = Question(quiz_id=quiz.id, question_text="F = ?", options=["ma", "m/a"], correct_answer="ma")
        db.add(q1)
        db.commit()
        stu_id, quiz_id, q1_id = stu.id, quiz.id, q1.id

    idem_key = f"quiz-idem-{uuid.uuid4().hex}"
    payload = QuizSubmit(quiz_id=quiz_id, answers=[{"question_id": q1_id, "selected_answer": "ma"}])

    def _submit(_):
        with Session() as s:
            u = s.query(User).filter(User.id == stu_id).first()
            return submit_quiz(submission=payload, idempotency_key=idem_key, current_user=u, db=s)

    with ThreadPoolExecutor(max_workers=4) as ex:
        outcomes = list(ex.map(_submit, range(4)))

    with Session() as db:
        attempts = db.query(QuizAttempt).filter(
            QuizAttempt.student_user_id == stu_id,
            QuizAttempt.quiz_id == quiz_id,
        ).all()
        assert len(attempts) == 1
        assert attempts[0].idempotency_key == idem_key

    assert all(r["score"] == 1 for r in outcomes)
    assert any(r.get("idempotent_replay") for r in outcomes)
    eng.dispose()
