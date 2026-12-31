"""
Guardian Notification Service for Edufeedia.
Ensures parent_notified is ONLY set True when a notification email is genuinely
accepted by SMTP. Supports safety alerts and weekly learning digests.
"""

import logging
from typing import Any, Dict, Optional

from sqlalchemy.orm import Session

from app.core.email_service import email_service
from app.models.models import SafetyIncident, User

logger = logging.getLogger("edufeedia.notifications")


class NotificationService:
    @staticmethod
    def notify_safety_incident(
        db: Session,
        incident: SafetyIncident,
        parent_user: Optional[User],
    ) -> bool:
        """
        Dispatches a high/critical safety alert email to the parent.
        Returns True strictly when the SMTP provider accepts the message.
        Never fabricates delivery in simulated dev mode.
        """
        if not parent_user or not parent_user.email:
            return False
        if (incident.severity or "").lower() not in ("high", "critical"):
            return False

        subject = f"Edufeedia Safety Alert: {incident.category.replace('_', ' ').title()}"
        body = (
            f"Hello {parent_user.first_name or 'Guardian'},\n\n"
            f"Edufeedia recorded a {incident.severity.upper()} safety event.\n"
            f"Source: {incident.source}\n"
            f"Category: {incident.category}\n"
            f"Action taken: {incident.action_taken}\n"
            f"Details: {incident.reason}\n\n"
            f"Review full details in your Parent Hub Safety tab.\n"
        )
        if not email_service.is_live_configured:
            logger.info(
                "[Notification Staged (SMTP unconfigured)] To: %s | Incident: %s | Category: %s",
                parent_user.email,
                incident.id,
                incident.category,
            )
            return False

        res = email_service._send_real_smtp_email(
            recipient_email=parent_user.email,
            subject=subject,
            plain_body=body,
        )
        return res.get("status") == "accepted_by_provider"

    @staticmethod
    def send_weekly_digest(
        parent_user: User,
        summary_data: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Dispatches a weekly learning summary digest email to a guardian."""
        subject = f"Edufeedia Weekly Summary for {summary_data.get('student_name', 'your learner')}"
        body = (
            f"Hello {parent_user.first_name or 'Guardian'},\n\n"
            f"Weekly summary ({summary_data.get('week_start')} to {summary_data.get('week_end')}):\n"
            f"- Lessons completed: {summary_data.get('lessons_completed', 0)}\n"
            f"- Quizzes taken: {summary_data.get('quizzes_taken', 0)}\n"
            f"- Average accuracy: {summary_data.get('average_accuracy', 0)}%\n"
            f"- AI tutor sessions: {summary_data.get('ai_tutor_sessions', 0)}\n"
            f"- Safety alerts: {summary_data.get('safety_incident_count', 0)}\n\n"
            f"{summary_data.get('parent_insight', '')}\n"
        )
        if not email_service.is_live_configured:
            return {"status": "simulated_local_dev", "recipient": parent_user.email}
        return email_service._send_real_smtp_email(
            recipient_email=parent_user.email,
            subject=subject,
            plain_body=body,
        )
