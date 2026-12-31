"""Regression test for PERF-1 / HP14: SQL LIKE wildcard escaping in catalog and kids search."""

import datetime
import os
import sys

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
os.environ["ENVIRONMENT"] = "test"

from app.database import Base
from app.models.models import ChildProfile, ContentItem, StudentProfile, User
from app.routers.content import _escape_like, explore_content
from app.routers.kids import kids_safe_search


def test_escape_like_escapes_wildcards_and_backslashes():
    assert _escape_like("100%_test\\x") == "100\\%\\_test\\\\x"


def test_explore_and_kids_search_treat_percent_and_underscore_literally():
    eng = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=eng)
    Session = sessionmaker(autocommit=False, autoflush=False, bind=eng)

    with Session() as db:
        parent = User(email="p_like@test.edu", role="parent", first_name="P", last_name="L", account_status="ACTIVE")
        db.add(parent)
        db.flush()
        child = ChildProfile(
            parent_user_id=parent.id,
            name="Kid",
            date_of_birth=datetime.date(2019, 1, 1),
        )
        db.add(child)
        db.add_all([
            ContentItem(
                title="Solar Energy Basics", source_url="https://example.com/solar",
                source_platform="youtube", type="video", board="CBSE",
                grade_level=5, subject="Science", topic="Energy",
                duration_minutes=5, safety_score=98, age_min=5, age_max=12,
                content_category="STEM", is_approved=True,
            ),
            ContentItem(
                title="100% Clean Air_Lab", source_url="https://example.com/air",
                source_platform="youtube", type="video", board="CBSE",
                grade_level=5, subject="Science", topic="Environment",
                duration_minutes=5, safety_score=98, age_min=5, age_max=12,
                content_category="STEM", is_approved=True,
            ),
        ])
        db.commit()
        db.refresh(parent)
        db.refresh(child)

        # explore_content with "%" matches ONLY the item containing literal "%"
        res_pct = explore_content(query="%", current_user=parent, db=db)
        assert [r["title"] for r in res_pct] == ["100% Clean Air_Lab"]

        # explore_content with "_" matches ONLY the item containing literal "_"
        res_us = explore_content(query="_", current_user=parent, db=db)
        assert [r["title"] for r in res_us] == ["100% Clean Air_Lab"]

        # kids_safe_search with "%" matches ONLY the literal "%" item
        kids_res = kids_safe_search(
            child_id=child.id, q="%", kids_ctx={"child": child, "parent": parent, "child_id": child.id}, db=db
        )
        assert [r["title"] for r in kids_res["items"]] == ["100% Clean Air_Lab"]
    eng.dispose()
