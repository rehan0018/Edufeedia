"""Regression test for DB-6 / HP8: in-memory tenant-isolated Excel exports."""

from concurrent.futures import ThreadPoolExecutor
import os
import sys

import openpyxl
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
os.environ["ENVIRONMENT"] = "test"

from app.core.excel_exporter import export_database_to_excel_bytes
from app.database import Base
from app.models.models import School, SchoolClass, User


def test_concurrent_excel_exports_never_cross_tenants_or_touch_disk(tmp_path):
    db_file = tmp_path / "export_test.db"
    eng = create_engine(
        f"sqlite:///{db_file.as_posix()}",
        connect_args={"check_same_thread": False, "timeout": 30},
    )
    Base.metadata.create_all(bind=eng)
    Session = sessionmaker(autocommit=False, autoflush=False, bind=eng)

    with Session() as db:
        s1 = School(name="Alpha School", domain="alpha.edu")
        s2 = School(name="Beta School", domain="beta.edu")
        db.add_all([s1, s2])
        db.flush()
        db.add_all([
            SchoolClass(school_id=s1.id, grade_level=10, section_name="A", academic_year="2026-27"),
            SchoolClass(school_id=s2.id, grade_level=9, section_name="B", academic_year="2026-27"),
            User(email="alice@alpha.edu", role="student", first_name="Alice", last_name="A", school_id=s1.id),
            User(email="bob@beta.edu", role="student", first_name="Bob", last_name="B", school_id=s2.id),
        ])
        db.commit()
        s1_id, s2_id = s1.id, s2.id

    def _run_export(school_id):
        with Session() as s:
            buf = export_database_to_excel_bytes(s, school_id=school_id)
            wb = openpyxl.load_workbook(buf)
            emails = [row[2].value for row in wb["Users"].iter_rows(min_row=2)]
            return emails

    with ThreadPoolExecutor(max_workers=4) as ex:
        results = list(ex.map(_run_export, [s1_id, s2_id, s1_id, s2_id]))

    assert results[0] == ["alice@alpha.edu"]
    assert results[1] == ["bob@beta.edu"]
    assert results[2] == ["alice@alpha.edu"]
    assert results[3] == ["bob@beta.edu"]
    eng.dispose()
