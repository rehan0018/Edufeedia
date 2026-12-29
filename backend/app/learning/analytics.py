from sqlalchemy.orm import Session
from typing import Dict, List, Any
import datetime

from app.models.models import QuizAttempt, Quiz, ContentItem, SpacedRepetitionSchedule, StudentProfile, TopicMastery
from app.core.algorithms import calculate_sm2

class StudentAnalyticsEngine:
    @staticmethod
    def get_student_mastery_report(db: Session, student_id: str) -> Dict[str, Any]:
        return compute_student_topic_mastery(db, student_id)

def compute_student_topic_mastery(db: Session, student_id: str) -> Dict[str, Any]:
    """
    Canonical mastery read model (unified with MasteryEngine's TopicMastery EMA scores).
    Uses authoritative TopicMastery rows as the source of truth when available, falling back
    to QuizAttempt aggregation for topics without a TopicMastery record yet.
    """
    attempts = db.query(QuizAttempt).filter(QuizAttempt.student_user_id == student_id).all()
    mastery_rows = db.query(TopicMastery).filter(TopicMastery.student_user_id == student_id).all()
    mastery_by_topic = {m.topic: m for m in mastery_rows}

    topic_stats: Dict[str, Dict[str, Any]] = {}

    for attempt in attempts:
        quiz = attempt.quiz
        if not quiz:
            continue
        topic = "General Knowledge"
        subject = "General"

        if quiz.content_item:
            topic = quiz.content_item.topic
            subject = quiz.content_item.subject
        elif quiz.title:
            topic = quiz.title.replace(" Quiz", "")

        if topic not in topic_stats:
            topic_stats[topic] = {
                "subject": subject,
                "topic": topic,
                "total_attempts": 0,
                "total_score": 0,
                "total_max": 0,
                "accuracy_percentage": 0.0,
                "is_weak": False,
                "status": "Proficient"
            }

        topic_stats[topic]["total_attempts"] += 1
        topic_stats[topic]["total_score"] += attempt.score
        topic_stats[topic]["total_max"] += attempt.max_score

    # Overlay authoritative TopicMastery EMA values (single definition shared with MasteryEngine)
    for topic_name, tm in mastery_by_topic.items():
        if topic_name not in topic_stats:
            topic_stats[topic_name] = {
                "subject": tm.subject or "General",
                "topic": topic_name,
                "total_attempts": tm.attempt_count or 0,
                "total_score": 0,
                "total_max": 0,
                "accuracy_percentage": round(float(tm.mastery_score or 0.0), 1),
                "is_weak": False,
                "status": "Proficient"
            }
        else:
            topic_stats[topic_name]["accuracy_percentage"] = round(float(tm.mastery_score or 0.0), 1)
            if tm.attempt_count and tm.attempt_count > topic_stats[topic_name]["total_attempts"]:
                topic_stats[topic_name]["total_attempts"] = tm.attempt_count

    # Calculate percentages and weak/strong classification
    weak_topics = []
    strong_topics = []
    remedial_queued = []

    today = datetime.date.today()

    for topic_name, data in topic_stats.items():
        if topic_name in mastery_by_topic:
            acc = float(mastery_by_topic[topic_name].mastery_score or 0.0)
            data["accuracy_percentage"] = round(acc, 1)
            has_metric = True
        elif data["total_max"] > 0:
            acc = (data["total_score"] / data["total_max"]) * 100.0
            data["accuracy_percentage"] = round(acc, 1)
            has_metric = True
        else:
            has_metric = False

        if has_metric:

            if acc < 60.0:
                data["is_weak"] = True
                data["status"] = "Needs Practice"
                weak_topics.append(data)

                # Automatically ensure an SM-2 spaced repetition schedule exists for this weak topic
                existing_schedule = db.query(SpacedRepetitionSchedule).filter(
                    SpacedRepetitionSchedule.student_user_id == student_id,
                    SpacedRepetitionSchedule.topic == topic_name
                ).first()

                if not existing_schedule:
                    # Queue priority review for tomorrow
                    new_sched = SpacedRepetitionSchedule(
                        student_user_id=student_id,
                        subject=data["subject"],
                        topic=topic_name,
                        interval_days=1,
                        repetition_number=0,
                        easiness_factor=2.00, # Lower easiness factor for challenging topics
                        next_review_date=today + datetime.timedelta(days=1)
                    )
                    db.add(new_sched)
                    remedial_queued.append(topic_name)
                elif existing_schedule.next_review_date > today + datetime.timedelta(days=2):
                    # Pull forward revision due date for weak topics
                    existing_schedule.next_review_date = today + datetime.timedelta(days=1)
                    existing_schedule.easiness_factor = max(1.30, float(existing_schedule.easiness_factor) - 0.20)
                    remedial_queued.append(topic_name)
            else:
                data["status"] = "Mastered" if acc >= 85.0 else "Good"
                strong_topics.append(data)

    if remedial_queued:
        db.commit()

    # Overall subject breakdown
    subject_scores: Dict[str, Dict[str, float]] = {}
    for data in topic_stats.values():
        sub = data["subject"]
        if sub not in subject_scores:
            subject_scores[sub] = {"score": 0, "max": 0}
        subject_scores[sub]["score"] += data["total_score"]
        subject_scores[sub]["max"] += data["total_max"]

    subject_mastery = []
    for sub, scores in subject_scores.items():
        pct = (scores["score"] / scores["max"] * 100.0) if scores["max"] > 0 else 100.0
        subject_mastery.append({
            "subject": sub,
            "mastery_percentage": round(pct, 1),
            "level": "Excellent" if pct >= 80 else ("Moderate" if pct >= 60 else "Attention Required")
        })

    # Fetch all upcoming active spaced repetition schedules
    schedules = db.query(SpacedRepetitionSchedule).filter(
        SpacedRepetitionSchedule.student_user_id == student_id
    ).order_by(SpacedRepetitionSchedule.next_review_date.asc()).all()

    upcoming_revisions = [
        {
            "topic": s.topic,
            "subject": s.subject,
            "interval_days": s.interval_days,
            "scheduled_date": s.next_review_date.isoformat() if s.next_review_date else "Today"
        }
        for s in schedules
    ]

    return {
        "student_id": student_id,
        "total_topics_evaluated": len(topic_stats),
        "weak_topic_count": len(weak_topics),
        "weak_topics": weak_topics,
        "strong_topics": strong_topics,
        "all_topics": list(topic_stats.values()),
        "subject_mastery": subject_mastery,
        "remedial_schedules_activated": remedial_queued,
        "upcoming_revisions": upcoming_revisions
    }
