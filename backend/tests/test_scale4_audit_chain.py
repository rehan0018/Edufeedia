"""
Regression tests for SCALE-4 / HP21:
- AuditLogger.log uses an isolated short session (never commits/rolls back caller session)
- audit_chain_head maintains a gapless, verifiable cryptographic hash chain under concurrency
- Includes a two-process PostgreSQL test (runs in CI Postgres job; skipped on SQLite)
"""

from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
import os
import sys

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
os.environ["ENVIRONMENT"] = "test"

from app.core.audit_logger import AuditLogger
from app.database import Base
from app.models.models import AuditChainHead, AuditEvent, School


def _pg_worker_emit(args):
    db_url, count, worker_idx = args
    eng = create_engine(db_url)
    Session = sessionmaker(autocommit=False, autoflush=False, bind=eng)
    try:
        for i in range(count):
            with Session() as s:
                AuditLogger.log(
                    db=s,
                    action=f"MP_EVENT_{worker_idx}_{i}",
                    resource_type="test",
                    resource_id=f"{worker_idx}-{i}",
                )
    finally:
        eng.dispose()


def test_audit_logger_does_not_commit_or_rollback_caller_session(tmp_path):
    db_file = tmp_path / "audit_iso.db"
    eng = create_engine(
        f"sqlite:///{db_file.as_posix()}",
        connect_args={"check_same_thread": False, "timeout": 30},
    )
    Base.metadata.create_all(bind=eng)
    Session = sessionmaker(autocommit=False, autoflush=False, bind=eng)

    with Session() as caller_db:
        # Stage an uncommitted business row on the caller session
        # (Note: on SQLite we avoid flush() before writing from a second connection because SQLite
        # holds a single database-wide write lock; production routes call AuditLogger.log after db.commit().)
        staged = School(name="Uncommitted School", domain="uncommitted.edu")
        caller_db.add(staged)

        ev = AuditLogger.log(
            db=caller_db,
            action="TEST_ISOLATION",
            resource_type="school",
            resource_id="pending",
        )
        assert ev.sequence_number == 1

        # Verify caller transaction can still be rolled back independently without losing the audit event
        caller_db.rollback()

    with Session() as check_db:
        assert check_db.query(School).filter(School.domain == "uncommitted.edu").first() is None
        assert check_db.query(AuditEvent).count() == 1
        assert check_db.query(AuditChainHead).filter(AuditChainHead.id == 1).first().last_sequence_number == 1
        integrity = AuditLogger.verify_chain_integrity(check_db)
        assert integrity["is_valid"] is True
        assert integrity["total_events_checked"] == 1
    eng.dispose()


def test_concurrent_audit_writes_produce_gapless_valid_chain(tmp_path):
    db_file = tmp_path / "audit_concurrent.db"
    eng = create_engine(
        f"sqlite:///{db_file.as_posix()}",
        connect_args={"check_same_thread": False, "timeout": 30},
    )
    Base.metadata.create_all(bind=eng)
    Session = sessionmaker(autocommit=False, autoflush=False, bind=eng)

    def _emit(idx):
        with Session() as s:
            AuditLogger.log(db=s, action="CONCURRENT_CHECK", resource_type="test", resource_id=str(idx))

    with ThreadPoolExecutor(max_workers=6) as ex:
        list(ex.map(_emit, range(24)))

    with Session() as db:
        seqs = [r[0] for r in db.query(AuditEvent.sequence_number).order_by(AuditEvent.sequence_number.asc()).all()]
        assert seqs == list(range(1, 25))
        integrity = AuditLogger.verify_chain_integrity(db)
        assert integrity["is_valid"] is True, integrity["violations"]
    eng.dispose()


@pytest.mark.skipif(
    not os.getenv("DATABASE_URL", "").startswith(("postgres://", "postgresql")),
    reason="Multi-process SELECT ... FOR UPDATE test requires PostgreSQL (run in CI postgres job).",
)
def test_two_processes_postgres_audit_chain_gapless():
    db_url = os.getenv("DATABASE_URL")
    eng = create_engine(db_url)
    Base.metadata.create_all(bind=eng)
    Session = sessionmaker(autocommit=False, autoflush=False, bind=eng)
    with Session() as db:
        before = db.query(AuditEvent).count()

    with ProcessPoolExecutor(max_workers=2) as pool:
        list(pool.map(_pg_worker_emit, [(db_url, 25, 0), (db_url, 25, 1)]))

    with Session() as db:
        after = db.query(AuditEvent).count()
        assert after - before == 50
        integrity = AuditLogger.verify_chain_integrity(db)
        assert integrity["is_valid"] is True, integrity["violations"]
    eng.dispose()
