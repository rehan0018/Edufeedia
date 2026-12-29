"""Regression test for DB-1 / HP2: constant SQL query count on /students/leaderboard."""

import os
import sys

from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
os.environ["ENVIRONMENT"] = "test"

from app.database import Base
from app.models.models import School, SchoolClass, StudentProfile, User
from app.routers.student import get_leaderboard


def _count_queries(eng, fn):
    count = 0

    def _on_exec(conn, cursor, statement, parameters, context, executemany):
        nonlocal count
        count += 1

    event.listen(eng, "before_cursor_execute", _on_exec)
    try:
        res = fn()
    finally:
        event.remove(eng, "before_cursor_execute", _on_exec)
    return res, count


def test_student_leaderboard_query_count_is_constant():
    eng = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=eng)
    Session = sessionmaker(autocommit=False, autoflush=False, bind=eng)

    with Session() as db:
        school = School(name="Apex", domain="apex-lb.edu")
        db.add(school)
        db.flush()
        sc = SchoolClass(school_id=school.id, grade_level=10, section_name="A", academic_year="2026-27")
        db.add(sc)
        db.flush()

        caller = None
        for i in range(4):
            u = User(email=f"lb{i}@apex-lb.edu", role="student", first_name=f"L{i}", last_name="Test", school_id=school.id)
            db.add(u)
            db.flush()
            db.add(StudentProfile(user_id=u.id, school_id=school.id, class_id=sc.id, xp_score=100 + i))
            if caller is None:
                caller = u
        db.commit()
        db.refresh(caller)
        _ = caller.id, caller.school_id

        res_4, q_4 = _count_queries(eng, lambda: get_leaderboard(current_user=caller, db=db))
        assert len(res_4) == 4

        for i in range(4, 24):
            u = User(email=f"lb{i}@apex-lb.edu", role="student", first_name=f"L{i}", last_name="Test", school_id=school.id)
            db.add(u)
            db.flush()
            db.add(StudentProfile(user_id=u.id, school_id=school.id, class_id=sc.id, xp_score=100 + i))
        db.commit()
        db.refresh(caller)
        _ = caller.id, caller.school_id

        res_24, q_24 = _count_queries(eng, lambda: get_leaderboard(current_user=caller, db=db))
        assert len(res_24) == 24
        assert q_4 == q_24 and q_24 <= 2, f"Expected constant <=2 queries, got q_4={q_4}, q_24={q_24}"
    eng.dispose()
