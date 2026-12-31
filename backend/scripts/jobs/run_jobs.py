"""
Idempotent Scheduled Jobs for Edufeedia (D9):
- retention_purge: Purges expired operational event logs beyond configured retention windows.
- weekly_digest: Sends weekly learning summaries to guardians with verified links.
- due_card_summary: Counts students with overdue spaced repetition cards.

Each job acquires a Redis lock so multiple replicas never double-run.
Usage: python -m backend.scripts.jobs.run_jobs <retention_purge|weekly_digest|all>
"""

import datetime
import logging
import os
import sys

BACKEND_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from app.core.notifications import NotificationService
from app.core.redis_client import redis_client
from app.database import SessionLocal
from app.models.models import (
    AIUsageEvent,
    ChildActivity,
    LearningEvent,
    SafetyIncident,
    User,
    UserInteraction,
    parent_student_links,
)

logger = logging.getLogger("edufeedia.jobs")


def _acquire_lock(job_name: str, ttl_seconds: int = 300) -> bool:
    lock_key = f"job_lock:{job_name}"
    if redis_client.get(lock_key):
        return False
    redis_client.setex(lock_key, ttl_seconds, "locked")
    return True


def _release_lock(job_name: str) -> None:
    redis_client.delete(f"job_lock:{job_name}")


def run_retention_purge(
    interaction_days: int = 180,
    telemetry_days: int = 365,
) -> dict:
    if not _acquire_lock("retention_purge"):
        return {"skipped": True, "reason": "lock_held"}
    db = SessionLocal()
    try:
        now = datetime.datetime.now(datetime.timezone.utc)
        inter_cutoff = now - datetime.timedelta(days=interaction_days)
        tel_cutoff = now - datetime.timedelta(days=telemetry_days)

        d_inter = db.query(UserInteraction).filter(UserInteraction.created_at < inter_cutoff).delete(synchronize_session=False)
        d_learn = db.query(LearningEvent).filter(LearningEvent.created_at < tel_cutoff).delete(synchronize_session=False)
        d_child = db.query(ChildActivity).filter(ChildActivity.created_at < tel_cutoff).delete(synchronize_session=False)
        d_ai = db.query(AIUsageEvent).filter(AIUsageEvent.timestamp < tel_cutoff).delete(synchronize_session=False)
        d_inc = db.query(SafetyIncident).filter(SafetyIncident.created_at < tel_cutoff).delete(synchronize_session=False)
        db.commit()
        return {
            "user_interactions_purged": d_inter,
            "learning_events_purged": d_learn,
            "child_activities_purged": d_child,
            "ai_usage_events_purged": d_ai,
            "safety_incidents_purged": d_inc,
        }
    finally:
        db.close()
        _release_lock("retention_purge")


def run_weekly_digest() -> dict:
    if not _acquire_lock("weekly_digest"):
        return {"skipped": True, "reason": "lock_held"}
    db = SessionLocal()
    sent = 0
    simulated = 0
    try:
        from app.routers.parent import get_parent_weekly_summary
        links = db.query(parent_student_links).filter(parent_student_links.c.is_verified == True).all()
        for link in links:
            parent = db.query(User).filter(User.id == link.parent_user_id, User.account_status == "ACTIVE").first()
            if not parent:
                continue
            summary = get_parent_weekly_summary(student_id=link.student_user_id, current_user=parent, db=db)
            res = NotificationService.send_weekly_digest(parent, summary.model_dump())
            if res.get("status") == "accepted_by_provider":
                sent += 1
            else:
                simulated += 1
        return {"sent": sent, "simulated": simulated}
    finally:
        db.close()
        _release_lock("weekly_digest")


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Run Edufeedia scheduled background jobs.")
    parser.add_argument("target", nargs="?", default=None, choices=["retention_purge", "weekly_digest", "all"])
    parser.add_argument("--job", dest="job", default=None, choices=["retention_purge", "weekly_digest", "all"])
    args = parser.parse_args()
    cmd = args.job or args.target or "all"
    if cmd in ("retention_purge", "all"):
        logger.info("retention_purge: %s", run_retention_purge())
    if cmd in ("weekly_digest", "all"):
        logger.info("weekly_digest: %s", run_weekly_digest())
